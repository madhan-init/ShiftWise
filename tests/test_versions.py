from __future__ import annotations

from unittest.mock import patch


def test_versions_endpoint_with_indexed_stats(client):
    fake_stats = [
        {"version": "2.7", "chunks": 200, "documents": 60},
        {"version": "3.3", "chunks": 200, "documents": 65},
        {"version": "3.5", "chunks": 200, "documents": 68},
    ]
    with patch("app.main.get_version_stats", return_value=fake_stats):
        r = client.get("/versions")

    assert r.status_code == 200
    data = r.json()
    assert data["supported_versions"] == ["2.7", "3.3", "3.5"]
    assert data["vector_db_ready"] is True
    assert len(data["indexed"]) == 3
    assert data["indexed"][0] == {"version": "2.7", "chunks": 200, "documents": 60}


def test_versions_endpoint_when_db_unavailable(client):
    with patch("app.main.get_version_stats", side_effect=RuntimeError("connection refused")):
        r = client.get("/versions")

    assert r.status_code == 200
    data = r.json()
    assert data["supported_versions"] == ["2.7", "3.3", "3.5"]
    assert data["vector_db_ready"] is False
    assert data["indexed"] == []
