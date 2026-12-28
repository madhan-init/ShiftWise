from __future__ import annotations


def test_root_serves_web_ui_html(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "ShiftWise" in r.text
    assert 'data-version="2.7"' in r.text
    assert 'data-version="3.3"' in r.text
    assert 'data-version="3.5"' in r.text
    assert "/static/app.js" in r.text


def test_static_styles_served(client):
    r = client.get("/static/styles.css")
    assert r.status_code == 200
    assert "text/css" in r.headers["content-type"]
    assert ".version-switch" in r.text


def test_static_js_served(client):
    r = client.get("/static/app.js")
    assert r.status_code == 200
    assert "javascript" in r.headers["content-type"]
    assert "/ask" in r.text
    assert "/diff" in r.text
    assert "/review-pr" in r.text
