from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from app.llm import LLMError, LLMResult
from app.pr_review import (
    build_diff_search_query,
    build_pr_review_prompt,
    parse_pr_diff,
    review_pr,
)

SAMPLE_PR_DIFF = """diff --git a/src/main/resources/application.properties b/src/main/resources/application.properties
index 1111111..2222222 100644
--- a/src/main/resources/application.properties
+++ b/src/main/resources/application.properties
@@ -1,2 +1,3 @@
 server.port=8080
+spring.redis.host=redis.internal
+server.max-http-header-size=16KB
diff --git a/src/main/java/com/acme/WebFilter.java b/src/main/java/com/acme/WebFilter.java
index 3333333..4444444 100644
--- a/src/main/java/com/acme/WebFilter.java
+++ b/src/main/java/com/acme/WebFilter.java
@@ -1,3 +1,4 @@
 package com.acme;
+import javax.servlet.Filter;
 public class WebFilter {}
"""


def _target_chunks_33():
    return [
        {
            "id": 101,
            "version": "3.3",
            "document": "org/springframework/boot/autoconfigure/data/redis/RedisProperties.java",
            "page": 2,
            "heading": "class RedisProperties",
            "start_line": 51,
            "end_line": 100,
            "content": '@ConfigurationProperties(prefix = "spring.data.redis")\npublic class RedisProperties {\n    private String host = "localhost";\n}',
            "score": 0.94,
            "metadata": {},
        },
        {
            "id": 102,
            "version": "3.3",
            "document": "org/springframework/boot/autoconfigure/web/ServerProperties.java",
            "page": 3,
            "heading": "class ServerProperties",
            "start_line": 101,
            "end_line": 150,
            "content": "private DataSize maxHttpRequestHeaderSize = DataSize.ofKilobytes(8);",
            "score": 0.91,
            "metadata": {},
        },
    ]


def test_parse_pr_diff_extracts_files_and_line_numbers():
    changes = parse_pr_diff(SAMPLE_PR_DIFF)
    assert len(changes) == 2

    props = changes[0]
    assert props.file == "src/main/resources/application.properties"
    assert props.added_lines == [
        (2, "spring.redis.host=redis.internal"),
        (3, "server.max-http-header-size=16KB"),
    ]

    java_file = changes[1]
    assert java_file.file == "src/main/java/com/acme/WebFilter.java"
    assert java_file.added_lines == [(2, "import javax.servlet.Filter;")]


def test_build_diff_search_query_includes_files_properties_and_imports():
    changes = parse_pr_diff(SAMPLE_PR_DIFF)
    query = build_diff_search_query(changes, SAMPLE_PR_DIFF)

    assert "src/main/resources/application.properties" in query
    assert "spring.redis.host" in query
    assert "server.max-http-header-size" in query
    assert "javax.servlet.Filter" in query


def test_build_pr_review_prompt_contains_version_and_citations():
    chunks = _target_chunks_33()
    prompt = build_pr_review_prompt(SAMPLE_PR_DIFF, "2.7", "3.3", chunks)

    assert "Spring Boot 2.7 to 3.3" in prompt
    assert "[RedisProperties.java, Page 2]" in prompt
    assert "[ServerProperties.java, Page 3]" in prompt
    assert "STRICT VERSION ISOLATION" in prompt


def test_review_pr_returns_structured_comments_and_filters_fake_citations():
    mock_embedder = MagicMock()
    mock_embedder.embed_text.return_value = [0.1] * 768

    llm_payload = {
        "summary": "Found 2 migration issues for Spring Boot 3.3.",
        "approved": True,  # Should be overridden to False because an error comment exists
        "comments": [
            {
                "file": "src/main/resources/application.properties",
                "line": 2,
                "severity": "error",
                "issue": "`spring.redis.host` was replaced in 3.3 [RedisProperties.java, Page 2].",
                "suggested_fix": "Rename to `spring.data.redis.host` [FakeDoc.java, Page 99].",
                "citations": ["[RedisProperties.java, Page 2]", "[FakeDoc.java, Page 99]"],
            },
            {
                "file": "src/main/resources/application.properties",
                "line": 3,
                "severity": "warning",
                "issue": "`server.max-http-header-size` was renamed.",
                "suggested_fix": "Use `server.max-http-request-header-size` [ServerProperties.java, Page 3].",
                "citations": ["[ServerProperties.java, Page 3]"],
            },
        ],
    }

    fake_llm = LLMResult(
        text=f"```json\n{json.dumps(llm_payload)}\n```",
        model="gemini-1.5-flash",
        input_tokens=250,
        output_tokens=90,
        cost_usd=0.000045,
        latency_ms=420.0,
        fallback_used=False,
    )

    with patch("app.pr_review.get_embedder", return_value=mock_embedder), \
         patch("app.pr_review._retrieve_chunks", return_value=(_target_chunks_33(), True)):
        res = review_pr(
            diff=SAMPLE_PR_DIFF,
            from_version="2.7.18",
            to_version="3.3.13",
            completer=lambda _p: fake_llm,
        )

    assert res.from_version == "2.7"
    assert res.to_version == "3.3"
    assert res.approved is False
    assert len(res.comments) == 2
    assert res.comments[0]["citations"] == ["[RedisProperties.java, Page 2]"]
    assert res.comments[1]["citations"] == ["[ServerProperties.java, Page 3]"]
    assert res.citations == ["[RedisProperties.java, Page 2]", "[ServerProperties.java, Page 3]"]


def test_review_pr_refuses_when_retrieval_unavailable():
    with patch("app.pr_review.get_embedder", side_effect=RuntimeError("Ollama down")), \
         patch("app.pr_review.complete") as mock_complete:
        res = review_pr(diff=SAMPLE_PR_DIFF, from_version="2.7", to_version="3.3")

    mock_complete.assert_not_called()
    assert res.model == "version-guard"
    assert res.approved is False
    assert res.comments == []
    assert res.citations == []
    assert "unavailable" in res.summary.lower()


def test_review_pr_handles_non_json_prose_fallback():
    mock_embedder = MagicMock()
    mock_embedder.embed_text.return_value = [0.1] * 768

    fake_llm = LLMResult(
        text="Update spring.redis.host per [RedisProperties.java, Page 2] and ignore [Bad.java, Page 8].",
        model="gemini-1.5-flash",
        input_tokens=150,
        output_tokens=30,
        cost_usd=0.00002,
        latency_ms=210.0,
        fallback_used=False,
    )

    with patch("app.pr_review.get_embedder", return_value=mock_embedder), \
         patch("app.pr_review._retrieve_chunks", return_value=(_target_chunks_33(), True)):
        res = review_pr(diff=SAMPLE_PR_DIFF, completer=lambda _p: fake_llm)

    assert res.approved is False
    assert res.comments == []
    assert res.citations == ["[RedisProperties.java, Page 2]"]


def test_review_pr_endpoint_success_and_usage_logged(client):
    mock_embedder = MagicMock()
    mock_embedder.embed_text.return_value = [0.1] * 768

    llm_payload = {
        "summary": "PR needs property rename before merge.",
        "approved": False,
        "comments": [
            {
                "file": "src/main/resources/application.properties",
                "line": 2,
                "severity": "error",
                "issue": "Deprecated key spring.redis.host",
                "suggested_fix": "Use spring.data.redis.host",
                "citations": ["[RedisProperties.java, Page 2]"],
            }
        ],
    }

    fake_llm = LLMResult(
        text=json.dumps(llm_payload),
        model="gemini-1.5-flash",
        input_tokens=210,
        output_tokens=75,
        cost_usd=0.000038,
        latency_ms=330.0,
        fallback_used=False,
    )

    with patch("app.pr_review.get_embedder", return_value=mock_embedder), \
         patch("app.pr_review._retrieve_chunks", return_value=(_target_chunks_33(), True)), \
         patch("app.main.complete", return_value=fake_llm):
        r = client.post(
            "/review-pr",
            json={"diff": SAMPLE_PR_DIFF, "from_version": "2.7", "to_version": "3.3"},
        )

    assert r.status_code == 200
    data = r.json()
    assert data["from_version"] == "2.7"
    assert data["to_version"] == "3.3"
    assert data["approved"] is False
    assert data["citations"] == ["[RedisProperties.java, Page 2]"]
    assert data["comments"][0]["severity"] == "error"
    assert data["comments"][0]["line"] == 2

    usage = client.get("/usage").json()
    assert usage["total_calls"] == 1
    assert usage["total_input_tokens"] == 210


def test_review_pr_endpoint_llm_failure_returns_502(client):
    mock_embedder = MagicMock()
    mock_embedder.embed_text.return_value = [0.1] * 768

    with patch("app.pr_review.get_embedder", return_value=mock_embedder), \
         patch("app.pr_review._retrieve_chunks", return_value=(_target_chunks_33(), True)), \
         patch("app.main.complete", side_effect=LLMError("Both models failed")):
        r = client.post("/review-pr", json={"diff": SAMPLE_PR_DIFF})

    assert r.status_code == 502
    assert "Both models failed" in r.json()["detail"]


def test_review_pr_endpoint_validation_422(client):
    assert client.post("/review-pr", json={}).status_code == 422
    assert client.post("/review-pr", json={"diff": ""}).status_code == 422
