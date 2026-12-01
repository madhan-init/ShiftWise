from __future__ import annotations

from unittest.mock import MagicMock, patch

from app.llm import LLMError, LLMResult
from app.rag import build_diff_prompt, compute_unified_diff, query_diff, query_rag


def _chunks_27():
    return [
        {
            "id": 10,
            "version": "2.7",
            "document": "org/springframework/boot/autoconfigure/data/redis/RedisProperties.java",
            "page": 1,
            "heading": "class RedisProperties",
            "start_line": 1,
            "end_line": 50,
            "content": '@ConfigurationProperties(prefix = "spring.redis")\npublic class RedisProperties {\n    private String host = "localhost";\n}',
            "score": 0.91,
            "metadata": {},
        }
    ]


def _chunks_33():
    return [
        {
            "id": 20,
            "version": "3.3",
            "document": "org/springframework/boot/autoconfigure/data/redis/RedisProperties.java",
            "page": 2,
            "heading": "class RedisProperties",
            "start_line": 51,
            "end_line": 100,
            "content": '@ConfigurationProperties(prefix = "spring.data.redis")\npublic class RedisProperties {\n    private String host = "localhost";\n}',
            "score": 0.93,
            "metadata": {},
        }
    ]


def test_query_rag_filters_wrong_version_chunks_defense_in_depth():
    mixed_chunks = _chunks_27() + _chunks_33()
    fake_llm_result = LLMResult(
        text="In 3.3 use spring.data.redis [RedisProperties.java, Page 2].",
        model="gemini-1.5-flash",
        input_tokens=100,
        output_tokens=20,
        cost_usd=0.00001,
        latency_ms=120.0,
        fallback_used=False,
    )

    with patch("app.rag.get_embedder"), \
         patch("app.rag.search_chunks", return_value=mixed_chunks), \
         patch("app.rag.complete") as mock_complete:
        mock_complete.return_value = fake_llm_result
        _res, citations = query_rag("redis prefix", version="3.3")

    prompt_passed = mock_complete.call_args[0][0]
    assert "spring.data.redis" in prompt_passed
    assert '"spring.redis"' not in prompt_passed
    assert citations == ["[RedisProperties.java, Page 2]"]


def test_query_rag_refuses_when_locked_version_has_no_chunks():
    with patch("app.rag.get_embedder"), \
         patch("app.rag.search_chunks", return_value=[]), \
         patch("app.rag.complete") as mock_complete:
        result, citations = query_rag("Is WebSecurityConfigurerAdapter available?", version="3.5")

    mock_complete.assert_not_called()
    assert result.model == "version-guard"
    assert "3.5" in result.text
    assert citations == []


def test_query_rag_refuses_when_retrieval_fails_with_version_lock():
    with patch("app.rag.get_embedder", side_effect=RuntimeError("Ollama down")), \
         patch("app.rag.complete") as mock_complete:
        result, citations = query_rag("What changed?", version="3.3")

    mock_complete.assert_not_called()
    assert result.model == "version-guard"
    assert "unavailable" in result.text.lower()
    assert citations == []


def test_compute_unified_diff_shows_property_change():
    from_c = [{"citation": "[RedisProperties.java, Page 1]", "content": _chunks_27()[0]["content"]}]
    to_c = [{"citation": "[RedisProperties.java, Page 2]", "content": _chunks_33()[0]["content"]}]
    diff_text = compute_unified_diff(from_c, to_c, "2.7", "3.3")

    assert "--- 2.7: [RedisProperties.java, Page 1]" in diff_text
    assert "+++ 3.3: [RedisProperties.java, Page 2]" in diff_text
    assert '-@ConfigurationProperties(prefix = "spring.redis")' in diff_text
    assert '+@ConfigurationProperties(prefix = "spring.data.redis")' in diff_text


def test_build_diff_prompt_separates_versions():
    from_c = [{"citation": "[RedisProperties.java, Page 1]", "heading": "Redis", "content": "old"}]
    to_c = [{"citation": "[RedisProperties.java, Page 2]", "heading": "Redis", "content": "new"}]
    prompt = build_diff_prompt("RedisProperties", "2.7", "3.3", from_c, to_c)

    assert "SPRING BOOT 2.7 CHUNKS" in prompt
    assert "SPRING BOOT 3.3 CHUNKS" in prompt
    assert "STRICT VERSION ISOLATION" in prompt


def test_query_diff_success_verifies_per_version_citations():
    mock_embedder = MagicMock()
    mock_embedder.embed_text.return_value = [0.2] * 768

    def fake_search(_emb, *, version=None, top_k=5, database_url=None):
        if version == "2.7":
            return _chunks_27()
        if version == "3.3":
            return _chunks_33()
        return []

    fake_llm = LLMResult(
        text=(
            "Prefix changed from `spring.redis` ([RedisProperties.java, Page 1]) "
            "to `spring.data.redis` ([RedisProperties.java, Page 2]). "
            "Ignored hallucination [Fake.java, Page 9]."
        ),
        model="gemini-1.5-flash",
        input_tokens=200,
        output_tokens=45,
        cost_usd=0.00003,
        latency_ms=310.0,
        fallback_used=False,
    )

    with patch("app.rag.get_embedder", return_value=mock_embedder), \
         patch("app.rag.search_chunks", side_effect=fake_search):
        res = query_diff(
            query="RedisProperties",
            from_version="2.7.18",
            to_version="3.3.13",
            completer=lambda _p: fake_llm,
        )

    mock_embedder.embed_text.assert_called_once_with("RedisProperties")
    assert res.from_version == "2.7"
    assert res.to_version == "3.3"
    assert res.from_citations == ["[RedisProperties.java, Page 1]"]
    assert res.to_citations == ["[RedisProperties.java, Page 2]"]
    assert len(res.from_chunks) == 1
    assert len(res.to_chunks) == 1
    assert '-@ConfigurationProperties(prefix = "spring.redis")' in res.unified_diff
    assert '+@ConfigurationProperties(prefix = "spring.data.redis")' in res.unified_diff


def test_diff_endpoint_success_and_usage_logged(client):
    mock_embedder = MagicMock()
    mock_embedder.embed_text.return_value = [0.1] * 768

    def fake_search(_emb, *, version=None, top_k=5, database_url=None):
        return _chunks_27() if version == "2.7" else _chunks_33()

    fake_llm = LLMResult(
        text="Moved prefix in [RedisProperties.java, Page 1] -> [RedisProperties.java, Page 2].",
        model="gemini-1.5-flash",
        input_tokens=180,
        output_tokens=40,
        cost_usd=0.000025,
        latency_ms=280.0,
        fallback_used=False,
    )

    with patch("app.rag.get_embedder", return_value=mock_embedder), \
         patch("app.rag.search_chunks", side_effect=fake_search), \
         patch("app.main.complete", return_value=fake_llm):
        r = client.post(
            "/diff",
            json={"query": "RedisProperties", "from_version": "2.7", "to_version": "3.3"},
        )

    assert r.status_code == 200
    data = r.json()
    assert data["from_version"] == "2.7"
    assert data["to_version"] == "3.3"
    assert data["from_citations"] == ["[RedisProperties.java, Page 1]"]
    assert data["to_citations"] == ["[RedisProperties.java, Page 2]"]
    assert data["from_chunks"][0]["citation"] == "[RedisProperties.java, Page 1]"
    assert data["to_chunks"][0]["citation"] == "[RedisProperties.java, Page 2]"
    assert "unified_diff" in data

    usage_resp = client.get("/usage").json()
    assert usage_resp["total_calls"] == 1
    assert usage_resp["total_input_tokens"] == 180


def test_diff_endpoint_llm_failure_returns_502(client):
    mock_embedder = MagicMock()
    mock_embedder.embed_text.return_value = [0.1] * 768

    with patch("app.rag.get_embedder", return_value=mock_embedder), \
         patch("app.rag.search_chunks", return_value=_chunks_27()), \
         patch("app.main.complete", side_effect=LLMError("Both models failed")):
        r = client.post("/diff", json={"query": "RedisProperties"})

    assert r.status_code == 502
    assert "Both models failed" in r.json()["detail"]


def test_diff_endpoint_validation_422(client):
    r = client.post("/diff", json={})
    assert r.status_code == 422
