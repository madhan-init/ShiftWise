from __future__ import annotations

from app.eval_harness import (
    EvalCase,
    count_wrong_version_chunks,
    load_eval_cases,
    run_evaluation,
    score_eval_case,
)
from scripts.run_eval import _dry_run_runner


def test_eval_80_dataset_has_80_valid_cases():
    cases = load_eval_cases("docs/eval_80.json")
    assert len(cases) == 80
    versions = {c.target_version for c in cases}
    assert versions == {"2.7", "3.3", "3.5"}
    refusals = [c for c in cases if c.should_refuse]
    assert len(refusals) >= 5


def test_count_wrong_version_chunks_detects_leakage():
    chunks = [
        {"version": "3.3", "document": "RedisProperties.java"},
        {"version": "2.7.18", "document": "RedisProperties.java"},
    ]
    assert count_wrong_version_chunks(chunks, "3.3") == 1
    assert count_wrong_version_chunks([chunks[0]], "3.3") == 0


def test_score_eval_case_flags_hallucinated_refusal_citation():
    case = EvalCase(
        id=10,
        question="Is WebSecurityConfigurerAdapter in Spring Boot 3.5?",
        target_version="3.5",
        category="out_of_scope",
        expected_document=None,
        should_refuse=True,
        expected_keywords=["not found"],
    )
    bad = score_eval_case(
        case,
        answer="Not found in Spring Boot 3.5 [Fake.java, Page 1].",
        citations=["[Fake.java, Page 1]"],
        retrieved_chunks=[],
    )
    assert bad.refusal_ok is False
    assert bad.version_isolated is False

    good = score_eval_case(
        case,
        answer="Not found in the indexed Spring Boot source code for version 3.5.",
        citations=[],
        retrieved_chunks=[],
    )
    assert good.refusal_ok is True
    assert good.version_isolated is True


def test_run_evaluation_dry_run_all_80_cases():
    cases = load_eval_cases("docs/eval_80.json")
    results, summary = run_evaluation(cases, _dry_run_runner)

    assert len(results) == 80
    assert summary.total_cases == 80
    assert summary.wrong_version_citations == 0
    assert summary.version_isolation_rate == 1.0
    assert summary.refusal_pass_rate == 1.0
    assert summary.keyword_pass_rate == 1.0
    assert summary.document_hit_rate == 1.0
