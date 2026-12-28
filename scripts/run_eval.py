"""CLI script to run the 80-question ShiftWise version-isolation evaluation suite."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from app.eval_harness import EvalCase, load_eval_cases, run_evaluation
from app.rag import _retrieve_chunks, format_citation, query_rag


def _dry_run_runner(case: EvalCase) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Synthetic runner verifying version-isolation and refusal behavior offline."""
    if case.should_refuse:
        answer = f"Not found in the indexed Spring Boot source code for version {case.target_version}."
        return answer, [], []

    doc = case.expected_document or "SpringBootProperties.java"
    chunk = {
        "version": case.target_version,
        "document": doc,
        "page": 1,
        "content": " ".join(case.expected_keywords),
    }
    citation = format_citation(doc, 1)
    keywords = ", ".join(case.expected_keywords)
    answer = f"In Spring Boot {case.target_version}, {keywords} is defined in {citation}."
    return answer, [citation], [chunk]


def _live_runner(case: EvalCase, top_k: int) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Execute case against live pgvector retrieval and configured LLM."""
    from app.config import get_settings

    settings = get_settings()
    chunks, _ok = _retrieve_chunks(case.question, case.target_version, top_k, settings)
    result, citations = query_rag(
        question=case.question,
        version=case.target_version,
        top_k=top_k,
        settings=settings,
    )
    return result.text, citations, chunks


def main() -> None:
    parser = argparse.ArgumentParser(description="Run ShiftWise 80-question version-isolation eval")
    parser.add_argument(
        "--dataset",
        type=Path,
        default=Path("docs/eval_80.json"),
        help="Path to evaluation dataset JSON",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=80,
        help="Number of questions to evaluate (default: 80)",
    )
    parser.add_argument(
        "--top-k",
        type=int,
        default=5,
        help="Top-k chunks to retrieve per question",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Run offline smoke evaluation without calling pgvector or LLM",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional path to write JSON evaluation summary",
    )
    args = parser.parse_args()

    cases = load_eval_cases(args.dataset)[: args.limit]
    runner = _dry_run_runner if args.dry_run else (lambda c: _live_runner(c, args.top_k))
    results, summary = run_evaluation(cases, runner)

    print("=== ShiftWise Evaluation Scorecard ===")
    print(f"Dataset:                  {args.dataset} ({summary.total_cases} cases)")
    print(f"Mode:                     {'dry-run' if args.dry_run else 'live'}")
    print(f"Wrong-Version Citations:  {summary.wrong_version_citations}")
    print(f"Version Isolation Rate:   {summary.version_isolation_rate * 100:.1f}%")
    print(
        f"Refusal Pass Rate:        {summary.refusal_pass_rate * 100:.1f}% "
        f"({summary.refusal_passed}/{summary.refusal_cases})"
    )
    print(f"Keyword Pass Rate:        {summary.keyword_pass_rate * 100:.1f}%")
    print(f"Document Citation Rate:   {summary.document_hit_rate * 100:.1f}%")

    if args.output:
        payload = {
            "summary": summary.__dict__,
            "results": [r.__dict__ for r in results],
        }
        args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"\nSaved detailed report to {args.output}")

    if summary.wrong_version_citations > 0:
        sys.exit(1)


if __name__ == "__main__":
    main()
