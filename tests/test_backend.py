from fastapi.testclient import TestClient
from backend import main


def test_guardrails(monkeypatch):
    main.counts.clear()
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    client = TestClient(main.app)
    def scan(data):
        return client.post("/scan", content=data, headers={"Content-Type": "application/pdf"})
    assert scan(b"abc").status_code == 415
    assert scan(b"%PDF-test").status_code == 503
    assert scan(bytes(main.LIMIT + 1)).status_code == 413
    for _ in range(3):
        scan(b"abc")
    assert scan(b"%PDF-test").status_code == 429


def test_forward(monkeypatch):
    main.counts.clear()
    async def fake_post(self, url, headers, json):
        assert headers["x-goog-api-key"] == "fixture"
        assert json["contents"][0]["parts"][1]["inline_data"]["mime_type"] == "image/jpeg"
        return main.httpx.Response(200, request=main.httpx.Request("POST", url),
            json={"candidates": [{"content": {"parts": [{"text": "BLURRY"}]}}]})
    monkeypatch.setenv("GEMINI_API_KEY", "fixture")
    monkeypatch.setattr(main.httpx.AsyncClient, "post", fake_post)
    r = TestClient(main.app).post("/scan", content=b"\xff\xd8\xff", headers={"Content-Type": "image/jpeg"})
    assert r.status_code == 200 and "BLURRY" in r.text and "fixture" not in r.text


def test_stream_limit_without_content_length(monkeypatch):
    main.counts.clear()
    monkeypatch.setattr(main, "LIMIT", 6)
    response = TestClient(main.app).post(
        "/scan", headers={"Content-Type": "application/pdf"},
        content=iter([b"%PDF-", b"12"]),
    )
    assert response.status_code == 413


def test_upstream_errors_are_sanitized(monkeypatch):
    main.counts.clear()

    async def fail(self, url, **kwargs):
        return main.httpx.Response(
            403, request=main.httpx.Request("POST", url),
            json={"error": "sensitive upstream details"},
        )

    monkeypatch.setenv("GEMINI_API_KEY", "fixture")
    monkeypatch.setattr(main.httpx.AsyncClient, "post", fail)
    r = TestClient(main.app).post(
        "/scan", content=b"%PDF-test", headers={"Content-Type": "application/pdf"}
    )
    assert r.status_code == 502
    assert r.json() == {"detail": "Scanning failed"}
