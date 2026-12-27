from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.config import Settings, get_settings
from app.llm import LLMResult, complete, get_embedder
from app.rag import (
    _retrieve_chunks,
    extract_citations,
    format_citation,
    normalize_version,
)

HUNK_HEADER_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
PROP_KEY_RE = re.compile(r"\b([a-z][a-z0-9-]*(?:\.[a-z0-9-]+)+)\b")
IMPORT_RE = re.compile(r"\b((?:javax|jakarta|org\.springframework)\.[A-Za-z0-9_.*]+)")


@dataclass
class PRFileChange:
    """Represents changed lines extracted from a single file in a unified git diff."""

    file: str
    added_lines: list[tuple[int, str]] = field(default_factory=list)
    removed_lines: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class PRReviewResult:
    """Structured result returned by the upgrade PR reviewer."""

    from_version: str
    to_version: str
    summary: str
    approved: bool
    comments: list[dict[str, Any]]
    citations: list[str]
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: float
    fallback_used: bool


def parse_pr_diff(diff_text: str) -> list[PRFileChange]:
    """Parse unified git diff text into per-file added/removed lines with target line numbers."""
    changes: list[PRFileChange] = []
    current: PRFileChange | None = None
    new_line_no = 0

    for raw_line in diff_text.splitlines():
        if raw_line.startswith("diff --git "):
            parts = raw_line.split()
            b_path = parts[3][2:] if len(parts) >= 4 and parts[3].startswith("b/") else parts[-1]
            current = PRFileChange(file=b_path)
            changes.append(current)
            new_line_no = 0
            continue

        if raw_line.startswith("+++ "):
            target = raw_line[4:].strip()
            if target != "/dev/null":
                clean_path = target[2:] if target.startswith("b/") else target
                if current is None or (current.file != clean_path and current.added_lines == [] and current.removed_lines == []):
                    if current is None:
                        current = PRFileChange(file=clean_path)
                        changes.append(current)
                    else:
                        current.file = clean_path
            continue

        if raw_line.startswith("--- ") or raw_line.startswith("index "):
            continue

        hunk_match = HUNK_HEADER_RE.match(raw_line)
        if hunk_match:
            new_line_no = int(hunk_match.group(1))
            if current is None:
                current = PRFileChange(file="patch")
                changes.append(current)
            continue

        if current is None:
            continue

        if raw_line.startswith("+"):
            current.added_lines.append((new_line_no, raw_line[1:]))
            new_line_no += 1
        elif raw_line.startswith("-"):
            current.removed_lines.append(raw_line[1:])
        elif raw_line.startswith(" "):
            new_line_no += 1

    return changes


def build_diff_search_query(changes: list[PRFileChange], raw_diff: str) -> str:
    """Build a focused retrieval query from changed filenames, property keys, and imports."""
    tokens: list[str] = []
    seen: set[str] = set()

    def _add(item: str) -> None:
        cleaned = item.strip()
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            tokens.append(cleaned)

    for ch in changes:
        _add(ch.file)
        for _ln, line in ch.added_lines:
            for match in PROP_KEY_RE.findall(line):
                _add(match)
            for imp in IMPORT_RE.findall(line):
                _add(imp)

    if tokens:
        return " ".join(tokens[:25])
    return raw_diff[:400].strip()


def build_pr_review_prompt(
    diff_text: str,
    from_version: str,
    to_version: str,
    target_chunks: list[dict[str, Any]],
) -> str:
    """Construct a structured prompt asking the LLM to review an upgrade PR with cited fixes."""
    context_blocks = []
    for idx, chunk in enumerate(target_chunks, start=1):
        citation = format_citation(chunk["document"], chunk["page"])
        heading = chunk.get("heading") or "Code snippet"
        context_blocks.append(
            f"--- Target {to_version} Context {idx}: {citation} (Scope: {heading}) ---\n"
            f"{chunk['content'].strip()}"
        )
    context_text = "\n\n".join(context_blocks)

    return f"""You are ShiftWise, a senior Spring Boot upgrade reviewer helping a tech lead review a pull request migrating from Spring Boot {from_version} to {to_version}.

### INSTRUCTIONS:
1. Review the PR diff below strictly against the indexed Spring Boot {to_version} source chunks provided.
2. Flag deprecated or renamed properties (e.g. properties that silently fail in {to_version}), outdated `javax.*` imports, legacy auto-configuration registration, or incompatible API usage.
3. CITATION REQUIREMENT: Every issue and suggested fix MUST cite exact retrieved chunks using `[DocumentName, Page X]`.
4. STRICT VERSION ISOLATION: Only cite chunks from Spring Boot {to_version} provided below. Never invent or guess citations.
5. OUTPUT FORMAT: Respond with ONLY valid JSON matching this schema:
{{
  "summary": "Brief overall assessment of the PR migration readiness",
  "approved": true or false,
  "comments": [
    {{
      "file": "path/to/file",
      "line": 12,
      "severity": "error" | "warning" | "info",
      "issue": "What is wrong for Spring Boot {to_version}",
      "suggested_fix": "Concrete fix with exact property/class name",
      "citations": ["[DocumentName, Page X]"]
    }}
  ]
}}

### SPRING BOOT {to_version} SOURCE CONTEXT:
{context_text}

### PULL REQUEST DIFF ({from_version} -> {to_version}):
{diff_text}

### JSON REVIEW:"""


def _strip_json_fences(raw_text: str) -> str:
    """Remove optional markdown code fences surrounding a JSON payload."""
    stripped = raw_text.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        return "\n".join(lines).strip()
    return stripped


def _parse_review_payload(
    raw_text: str,
    valid_citations: set[str],
) -> tuple[str, bool, list[dict[str, Any]], list[str]]:
    """Parse JSON review output and verify every citation against retrieved chunks."""
    cleaned = _strip_json_fences(raw_text)
    verified_all: list[str] = []
    seen_all: set[str] = set()

    def _collect_verified(cites: list[str]) -> list[str]:
        kept: list[str] = []
        for c in cites:
            if c in valid_citations and c not in kept:
                kept.append(c)
            if c in valid_citations and c not in seen_all:
                seen_all.add(c)
                verified_all.append(c)
        return kept

    try:
        payload = json.loads(cleaned)
        if not isinstance(payload, dict):
            raise ValueError("Expected JSON object")
    except Exception:
        cites = _collect_verified(extract_citations(raw_text))
        return raw_text.strip(), False, [], cites

    summary = str(payload.get("summary") or "Upgrade PR review completed.")
    raw_comments = payload.get("comments") or []
    verified_comments: list[dict[str, Any]] = []

    for item in raw_comments:
        if not isinstance(item, dict):
            continue
        severity = str(item.get("severity", "warning")).lower()
        if severity not in {"error", "warning", "info"}:
            severity = "warning"

        raw_line = item.get("line")
        line_no = int(raw_line) if isinstance(raw_line, int) or (isinstance(raw_line, str) and raw_line.isdigit()) else None

        comment_cites = list(item.get("citations") or [])
        comment_cites.extend(extract_citations(str(item.get("issue", ""))))
        comment_cites.extend(extract_citations(str(item.get("suggested_fix", ""))))
        verified_cites = _collect_verified(comment_cites)

        verified_comments.append(
            {
                "file": str(item.get("file") or "unknown"),
                "line": line_no,
                "severity": severity,
                "issue": str(item.get("issue") or ""),
                "suggested_fix": str(item.get("suggested_fix") or ""),
                "citations": verified_cites,
            }
        )

    _collect_verified(extract_citations(summary))
    has_errors = any(c["severity"] == "error" for c in verified_comments)
    approved = bool(payload.get("approved", not has_errors)) and not has_errors
    return summary, approved, verified_comments, verified_all


def review_pr(
    diff: str,
    from_version: str = "2.7",
    to_version: str = "3.3",
    top_k: int = 5,
    settings: Settings | None = None,
    completer: Callable[..., LLMResult] | None = None,
) -> PRReviewResult:
    """Review an upgrade PR diff against version-locked Spring Boot source chunks."""
    settings = settings or get_settings()
    call_llm = completer or complete
    norm_from = normalize_version(from_version) or from_version
    norm_to = normalize_version(to_version) or to_version

    changes = parse_pr_diff(diff)
    search_query = build_diff_search_query(changes, diff)

    query_embedding: list[float] | None = None
    try:
        query_embedding = get_embedder(settings).embed_text(search_query)
    except Exception:
        query_embedding = None

    chunks: list[dict[str, Any]] = []
    retrieval_ok = False
    if query_embedding is not None:
        chunks, retrieval_ok = _retrieve_chunks(
            search_query,
            norm_to,
            top_k,
            settings,
            query_embedding=query_embedding,
        )

    if not chunks:
        reason = (
            f"No indexed Spring Boot {norm_to} source chunks matched this PR diff."
            if retrieval_ok
            else f"Source retrieval is unavailable for Spring Boot {norm_to}; refusing ungrounded PR review."
        )
        return PRReviewResult(
            from_version=norm_from,
            to_version=norm_to,
            summary=reason,
            approved=False,
            comments=[],
            citations=[],
            model="version-guard",
            input_tokens=0,
            output_tokens=0,
            cost_usd=0.0,
            latency_ms=0.0,
            fallback_used=False,
        )

    valid_citations = {format_citation(c["document"], c["page"]) for c in chunks}
    prompt = build_pr_review_prompt(diff, norm_from, norm_to, chunks)
    llm_result = call_llm(prompt)

    summary, approved, comments, citations = _parse_review_payload(llm_result.text, valid_citations)
    return PRReviewResult(
        from_version=norm_from,
        to_version=norm_to,
        summary=summary,
        approved=approved,
        comments=comments,
        citations=citations,
        model=llm_result.model,
        input_tokens=llm_result.input_tokens,
        output_tokens=llm_result.output_tokens,
        cost_usd=llm_result.cost_usd,
        latency_ms=llm_result.latency_ms,
        fallback_used=llm_result.fallback_used,
    )
