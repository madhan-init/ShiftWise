from __future__ import annotations

import difflib
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings
from app.llm import LLMResult, complete, get_embedder
from app.vector_db import search_chunks

logger = logging.getLogger(__name__)

CITATION_REGEX = re.compile(r"\[([^,\]]+),\s*Page\s*(\d+)\]", re.IGNORECASE)


@dataclass(frozen=True)
class DiffResult:
    summary: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: float
    fallback_used: bool
    from_version: str
    to_version: str
    from_chunks: list[dict[str, Any]]
    to_chunks: list[dict[str, Any]]
    from_citations: list[str]
    to_citations: list[str]
    unified_diff: str


def normalize_version(version: str | None) -> str | None:
    """Normalize version string e.g. '3.3.13' -> '3.3'."""
    if not version:
        return None
    parts = version.strip().split(".")
    if len(parts) >= 2:
        return f"{parts[0]}.{parts[1]}"
    return version.strip()


def format_citation(document: str, page: int) -> str:
    """Format citation tag as [filename, Page X]."""
    doc_name = Path(document).name
    return f"[{doc_name}, Page {page}]"


def extract_citations(text: str) -> list[str]:
    """Extract all [document, Page X] citation tags from a text string."""
    matches = CITATION_REGEX.findall(text)
    citations = []
    seen = set()
    for doc, page in matches:
        tag = f"[{doc.strip()}, Page {page.strip()}]"
        if tag not in seen:
            seen.add(tag)
            citations.append(tag)
    return citations


def _filter_chunks_by_version(
    chunks: list[dict[str, Any]],
    norm_version: str | None,
) -> list[dict[str, Any]]:
    """Defense-in-depth version isolation filter."""
    if not norm_version:
        return chunks
    return [c for c in chunks if normalize_version(c.get("version")) == norm_version]


def _retrieve_chunks(
    query: str,
    version: str | None,
    top_k: int,
    settings: Settings,
    query_embedding: list[float] | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Embed query if needed and retrieve version-filtered chunks.

    Returns (chunks, retrieval_ok).
    """
    try:
        if query_embedding is None:
            embedder = get_embedder(settings)
            query_embedding = embedder.embed_text(query)
        raw_chunks = search_chunks(
            query_embedding,
            version=version,
            top_k=top_k,
            database_url=settings.database_url,
        )
        return _filter_chunks_by_version(raw_chunks, version), True
    except Exception as exc:
        logger.warning("Vector retrieval failed or unavailable (%s).", exc)
        return [], False


def _refusal_result(message: str) -> LLMResult:
    """Return a zero-cost deterministic refusal result without calling the LLM."""
    return LLMResult(
        text=message,
        model="version-guard",
        input_tokens=0,
        output_tokens=0,
        cost_usd=0.0,
        latency_ms=0.0,
        fallback_used=False,
    )


def build_rag_prompt(
    question: str,
    chunks: list[dict[str, Any]],
    version: str | None = None,
) -> str:
    """Construct prompt with retrieved context chunks, version constraints, and citation rules."""
    context_blocks = []
    for idx, c in enumerate(chunks, start=1):
        citation = format_citation(c["document"], c["page"])
        ver = c.get("version", "unknown")
        heading = c.get("heading") or "Code snippet"
        block = (
            f"--- Context {idx}: {citation} (Version: {ver}, Scope: {heading}) ---\n"
            f"{c['content'].strip()}\n"
        )
        context_blocks.append(block)

    context_text = "\n".join(context_blocks)
    ver_str = version or "Any (check each chunk's version)"

    prompt = f"""You are ShiftWise, an expert AI assistant specializing in Spring Boot code migration and version differences.

### INSTRUCTIONS:
1. Answer the developer's question accurately using ONLY the provided Spring Boot source code and configuration chunks.
2. CITATION REQUIREMENT: For every fact, property name, class, import, or code change you state, you MUST cite the exact source using the citation tag provided in the context, formatted exactly as: [DocumentName, Page X].
3. STRICT VERSION ISOLATION:
   - Target version requested: {ver_str}.
   - Rely strictly on code tagged with this version.
   - Do NOT cite or mix code from unrequested versions unless the question explicitly asks for a comparison between two versions.
4. OUT-OF-SCOPE / UNANSWERABLE QUESTIONS:
   - If a class, property, or concept cannot be found in the provided Spring Boot source context (e.g. it belongs to external libraries like Spring Security, Spring Cloud, or was removed), state explicitly:
     "This class/property is not found in the indexed Spring Boot source code for version {ver_str}."
   - Do NOT guess, invent, or hallucinate citations.

### RETRIEVED CONTEXT CHUNKS:
{context_text}

### DEVELOPER QUESTION:
{question}

### ANSWER:"""
    return prompt


def query_rag(
    question: str,
    version: str | None = None,
    top_k: int = 5,
    settings: Settings | None = None,
    completer: Callable[..., LLMResult] | None = None,
) -> tuple[LLMResult, list[str]]:
    """Execute RAG pipeline: retrieve chunks, build prompt with citations, call LLM, and verify citations."""
    settings = settings or get_settings()
    call_llm = completer or complete
    norm_version = normalize_version(version)

    chunks, retrieval_ok = _retrieve_chunks(question, norm_version, top_k, settings)

    if chunks:
        valid_citations = {format_citation(c["document"], c["page"]) for c in chunks}
        prompt = build_rag_prompt(question, chunks, version=norm_version)
        result = call_llm(prompt)

        cited_in_text = extract_citations(result.text)
        verified = [c for c in cited_in_text if c in valid_citations]
        return result, verified

    if norm_version is not None:
        reason = (
            f"No indexed Spring Boot source code chunks were found for version {norm_version}."
            if retrieval_ok
            else f"Source retrieval is unavailable for version {norm_version}; refusing ungrounded answer."
        )
        return _refusal_result(reason), []

    # Fallback to direct completion only when no version lock was requested and retrieval is unavailable
    result = call_llm(question)
    return result, []


def _format_chunk_for_diff(chunk: dict[str, Any]) -> dict[str, Any]:
    """Attach normalized citation field to a retrieved chunk."""
    return {
        "version": str(chunk.get("version", "")),
        "document": str(chunk["document"]),
        "page": int(chunk["page"]),
        "heading": chunk.get("heading"),
        "start_line": int(chunk["start_line"]),
        "end_line": int(chunk["end_line"]),
        "content": str(chunk["content"]),
        "citation": format_citation(chunk["document"], chunk["page"]),
        "score": float(chunk.get("score", 0.0)),
    }


def compute_unified_diff(
    from_chunks: list[dict[str, Any]],
    to_chunks: list[dict[str, Any]],
    from_version: str,
    to_version: str,
) -> str:
    """Build a unified diff comparing the top retrieved chunks across two versions."""
    from_text = "\n\n".join(c["content"].strip() for c in from_chunks).splitlines()
    to_text = "\n\n".join(c["content"].strip() for c in to_chunks).splitlines()

    from_label = from_chunks[0]["citation"] if from_chunks else f"Spring Boot {from_version}"
    to_label = to_chunks[0]["citation"] if to_chunks else f"Spring Boot {to_version}"

    diff_lines = difflib.unified_diff(
        from_text,
        to_text,
        fromfile=f"{from_version}: {from_label}",
        tofile=f"{to_version}: {to_label}",
        lineterm="",
    )
    return "\n".join(diff_lines)


def build_diff_prompt(
    query: str,
    from_version: str,
    to_version: str,
    from_chunks: list[dict[str, Any]],
    to_chunks: list[dict[str, Any]],
) -> str:
    """Construct a side-by-side comparison prompt for two Spring Boot versions."""

    def _render_section(ver: str, chunks: list[dict[str, Any]]) -> str:
        if not chunks:
            return f"(No indexed chunks found for version {ver})"
        blocks = []
        for idx, c in enumerate(chunks, start=1):
            heading = c.get("heading") or "Code snippet"
            blocks.append(
                f"--- {ver} Chunk {idx}: {c['citation']} (Scope: {heading}) ---\n"
                f"{c['content'].strip()}"
            )
        return "\n\n".join(blocks)

    from_section = _render_section(from_version, from_chunks)
    to_section = _render_section(to_version, to_chunks)

    return f"""You are ShiftWise, an expert AI assistant comparing Spring Boot releases.

### INSTRUCTIONS:
1. Compare Spring Boot {from_version} and Spring Boot {to_version} strictly using ONLY the chunks provided below.
2. Clearly summarize what was added, removed, renamed, or changed between {from_version} and {to_version}.
3. CITATION REQUIREMENT: Cite every claim using the exact [DocumentName, Page X] tags from each version's chunks.
4. STRICT VERSION ISOLATION: Never attribute a {to_version} snippet to {from_version} or vice versa.
5. If one or both versions have no matching chunks, explicitly state what is missing rather than guessing.

### SPRING BOOT {from_version} CHUNKS:
{from_section}

### SPRING BOOT {to_version} CHUNKS:
{to_section}

### COMPARISON TOPIC:
{query}

### SIDE-BY-SIDE MIGRATION SUMMARY:"""


def query_diff(
    query: str,
    from_version: str = "2.7",
    to_version: str = "3.3",
    top_k: int = 5,
    settings: Settings | None = None,
    completer: Callable[..., LLMResult] | None = None,
) -> DiffResult:
    """Retrieve chunks for two Spring Boot versions, build unified diff, and summarize changes."""
    settings = settings or get_settings()
    call_llm = completer or complete
    norm_from = normalize_version(from_version) or from_version
    norm_to = normalize_version(to_version) or to_version

    query_embedding: list[float] | None = None
    try:
        query_embedding = get_embedder(settings).embed_text(query)
    except Exception as exc:
        logger.warning("Embedding failed during diff (%s).", exc)
        return DiffResult(
            summary=f"Source retrieval is unavailable to compare {norm_from} and {norm_to}.",
            model="version-guard",
            input_tokens=0,
            output_tokens=0,
            cost_usd=0.0,
            latency_ms=0.0,
            fallback_used=False,
            from_version=norm_from,
            to_version=norm_to,
            from_chunks=[],
            to_chunks=[],
            from_citations=[],
            to_citations=[],
            unified_diff="",
        )

    raw_from, ok_from = _retrieve_chunks(query, norm_from, top_k, settings, query_embedding=query_embedding)
    raw_to, ok_to = _retrieve_chunks(query, norm_to, top_k, settings, query_embedding=query_embedding)

    from_chunks = [_format_chunk_for_diff(c) for c in raw_from]
    to_chunks = [_format_chunk_for_diff(c) for c in raw_to]

    if not from_chunks and not to_chunks:
        reason = (
            f"No indexed Spring Boot source code chunks found for versions {norm_from} or {norm_to}."
            if (ok_from or ok_to)
            else f"Source retrieval is unavailable for versions {norm_from} and {norm_to}."
        )
        return DiffResult(
            summary=reason,
            model="version-guard",
            input_tokens=0,
            output_tokens=0,
            cost_usd=0.0,
            latency_ms=0.0,
            fallback_used=False,
            from_version=norm_from,
            to_version=norm_to,
            from_chunks=[],
            to_chunks=[],
            from_citations=[],
            to_citations=[],
            unified_diff="",
        )

    unified = compute_unified_diff(from_chunks, to_chunks, norm_from, norm_to)
    prompt = build_diff_prompt(query, norm_from, norm_to, from_chunks, to_chunks)
    llm_result = call_llm(prompt)

    cited = extract_citations(llm_result.text)
    valid_from = {c["citation"] for c in from_chunks}
    valid_to = {c["citation"] for c in to_chunks}

    from_citations = [c for c in cited if c in valid_from]
    to_citations = [c for c in cited if c in valid_to]

    return DiffResult(
        summary=llm_result.text,
        model=llm_result.model,
        input_tokens=llm_result.input_tokens,
        output_tokens=llm_result.output_tokens,
        cost_usd=llm_result.cost_usd,
        latency_ms=llm_result.latency_ms,
        fallback_used=llm_result.fallback_used,
        from_version=norm_from,
        to_version=norm_to,
        from_chunks=from_chunks,
        to_chunks=to_chunks,
        from_citations=from_citations,
        to_citations=to_citations,
        unified_diff=unified,
    )
