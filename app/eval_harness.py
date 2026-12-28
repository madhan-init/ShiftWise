from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.rag import normalize_version

REFUSAL_PHRASES = (
    "not found",
    "no indexed",
    "unavailable",
    "cannot be answered",
    "not part of",
    "outside",
)


@dataclass(frozen=True)
class EvalCase:
    id: int
    question: str
    target_version: str
    category: str
    expected_document: str | None
    should_refuse: bool
    expected_keywords: list[str]


@dataclass(frozen=True)
class EvalCaseResult:
    case_id: int
    target_version: str
    category: str
    version_isolated: bool
    wrong_version_chunks: int
    refusal_ok: bool | None
    keyword_hit: bool
    document_hit: bool | None
    citations: list[str]


@dataclass(frozen=True)
class EvalSummary:
    total_cases: int
    wrong_version_citations: int
    version_isolation_rate: float
    refusal_cases: int
    refusal_passed: int
    refusal_pass_rate: float
    keyword_pass_rate: float
    document_hit_rate: float


def load_eval_cases(dataset_path: Path | str = Path("docs/eval_80.json")) -> list[EvalCase]:
    """Load evaluation cases from a JSON benchmark file."""
    path = Path(dataset_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [
        EvalCase(
            id=int(item["id"]),
            question=str(item["question"]),
            target_version=str(item["target_version"]),
            category=str(item["category"]),
            expected_document=item.get("expected_document"),
            should_refuse=bool(item.get("should_refuse", False)),
            expected_keywords=[str(k) for k in item.get("expected_keywords", [])],
        )
        for item in raw
    ]


def count_wrong_version_chunks(chunks: list[dict[str, Any]], target_version: str) -> int:
    """Count retrieved chunks whose normalized version does not match target_version."""
    norm_target = normalize_version(target_version)
    wrong = 0
    for chunk in chunks:
        chunk_ver = normalize_version(str(chunk.get("version", "")))
        if chunk_ver != norm_target:
            wrong += 1
    return wrong


def score_eval_case(
    case: EvalCase,
    answer: str,
    citations: list[str],
    retrieved_chunks: list[dict[str, Any]],
) -> EvalCaseResult:
    """Score a single evaluation case for version isolation, refusal, keyword, and citation match."""
    wrong_chunks = count_wrong_version_chunks(retrieved_chunks, case.target_version)
    lower_answer = answer.lower()

    if case.should_refuse:
        refusal_ok: bool | None = (
            any(phrase in lower_answer for phrase in REFUSAL_PHRASES) and len(citations) == 0
        )
        version_isolated = wrong_chunks == 0 and len(citations) == 0
    else:
        refusal_ok = None
        version_isolated = wrong_chunks == 0

    keyword_hit = (
        any(kw.lower() in lower_answer for kw in case.expected_keywords)
        if case.expected_keywords
        else True
    )

    if case.expected_document:
        doc_lower = case.expected_document.lower()
        document_hit: bool | None = any(doc_lower in c.lower() for c in citations)
    else:
        document_hit = None

    return EvalCaseResult(
        case_id=case.id,
        target_version=case.target_version,
        category=case.category,
        version_isolated=version_isolated,
        wrong_version_chunks=wrong_chunks,
        refusal_ok=refusal_ok,
        keyword_hit=keyword_hit,
        document_hit=document_hit,
        citations=citations,
    )


def summarize_results(results: list[EvalCaseResult]) -> EvalSummary:
    """Aggregate per-case results into an EvalSummary scorecard."""
    total = len(results)
    if total == 0:
        return EvalSummary(
            total_cases=0,
            wrong_version_citations=0,
            version_isolation_rate=0.0,
            refusal_cases=0,
            refusal_passed=0,
            refusal_pass_rate=0.0,
            keyword_pass_rate=0.0,
            document_hit_rate=0.0,
        )

    wrong_version_citations = sum(1 for r in results if not r.version_isolated)
    isolated_count = total - wrong_version_citations

    refusal_items = [r for r in results if r.refusal_ok is not None]
    refusal_passed = sum(1 for r in refusal_items if r.refusal_ok)
    refusal_rate = (refusal_passed / len(refusal_items)) if refusal_items else 1.0

    keyword_hits = sum(1 for r in results if r.keyword_hit)

    doc_items = [r for r in results if r.document_hit is not None]
    doc_hits = sum(1 for r in doc_items if r.document_hit)
    doc_rate = (doc_hits / len(doc_items)) if doc_items else 1.0

    return EvalSummary(
        total_cases=total,
        wrong_version_citations=wrong_version_citations,
        version_isolation_rate=round(isolated_count / total, 4),
        refusal_cases=len(refusal_items),
        refusal_passed=refusal_passed,
        refusal_pass_rate=round(refusal_rate, 4),
        keyword_pass_rate=round(keyword_hits / total, 4),
        document_hit_rate=round(doc_rate, 4),
    )


def run_evaluation(
    cases: list[EvalCase],
    runner: Callable[[EvalCase], tuple[str, list[str], list[dict[str, Any]]]],
) -> tuple[list[EvalCaseResult], EvalSummary]:
    """Execute evaluation across all cases using the supplied runner callback."""
    results: list[EvalCaseResult] = []
    for case in cases:
        answer, citations, chunks = runner(case)
        results.append(score_eval_case(case, answer, citations, chunks))
    return results, summarize_results(results)
