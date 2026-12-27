"""Tests for scanner.py (file validation, pypdf text extraction, Gemini error handling)."""

import httpx
import pytest

from scanner import (
    DEFAULT_GEMINI_MODEL,
    MAX_FILE_SIZE_BYTES,
    ScanError,
    extract_report_text,
    extract_with_gemini,
    load_gemini_api_key,
    load_gemini_model,
    resize_image_bytes,
    validate_and_load_file,
)


def _make_pdf_bytes(text: str = "") -> bytes:
    """Build a minimal valid single-page PDF with optional embedded text."""
    stream = ""
    if text:
        escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET"
    stream_bytes = stream.encode("latin-1")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>\nendobj\n",
        f"4 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
        + stream_bytes
        + b"\nendstream\nendobj\n",
        b"5 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>\nendobj\n",
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(buf))
        buf.extend(obj)

    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n".encode("latin-1"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))

    buf.extend(
        (
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("latin-1")
    )
    return bytes(buf)


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_validate_rejects_unsupported_extension():
    with pytest.raises(ScanError, match="Unsupported file type"):
        validate_and_load_file("notes.txt", b"hello")


def test_validate_rejects_empty_file():
    with pytest.raises(ScanError, match="no data returned"):
        validate_and_load_file("report.jpg", b"")


def test_validate_rejects_oversized_file():
    huge = b"a" * (MAX_FILE_SIZE_BYTES + 1)
    with pytest.raises(ScanError, match="too large"):
        validate_and_load_file("report.png", huge)


def test_validate_rejects_corrupt_pdf():
    with pytest.raises(ScanError, match="Could not open this PDF"):
        validate_and_load_file("broken.pdf", b"not a pdf")


def test_text_pdf_extracts_locally_without_gemini_or_consent():
    pdf_bytes = _make_pdf_bytes("Hemoglobin 10.2 g/dL 12.0 - 15.5")
    selected = validate_and_load_file("report.pdf", pdf_bytes)
    assert selected.is_pdf
    assert selected.page_count == 1

    result = extract_report_text(selected, api_key="", consent_given=False)
    assert result.source == "text_pdf"
    assert result.used_gemini is False
    assert "Hemoglobin 10.2 g/dL 12.0 - 15.5" in result.text


def test_scanned_pdf_falls_back_to_gemini_and_requires_consent():
    scanned_pdf = _make_pdf_bytes("")
    selected = validate_and_load_file("scan.pdf", scanned_pdf)

    with pytest.raises(ScanError, match="consent"):
        extract_report_text(selected, api_key="test-key", consent_given=False)


def test_gemini_requires_api_key():
    selected = validate_and_load_file("report.jpg", b"\xff\xd8\xff\xe0fakejpeg")
    with pytest.raises(ScanError, match="GEMINI_API_KEY is missing"):
        extract_with_gemini(selected, api_key="   ", consent_given=True)


def test_load_gemini_api_key_from_env_file(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text('# comment\nexport GEMINI_API_KEY="secret=value"\n', encoding="utf-8")
    assert load_gemini_api_key(env_file) == "secret=value"


def test_load_gemini_api_key_missing_returns_empty(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert load_gemini_api_key(tmp_path / ".env") == ""


def test_gemini_success_extracts_clean_lines():
    selected = validate_and_load_file("report.png", b"\x89PNGfakepng")

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-goog-api-key"] == "demo-key"
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": "```\nHemoglobin 10.2 g/dL 12.0 - 15.5\nTSH 2.1 mIU/L 0.4 - 4.0\n```"
                                }
                            ]
                        }
                    }
                ]
            },
        )

    result = extract_with_gemini(
        selected,
        api_key="demo-key",
        consent_given=True,
        client=_mock_client(handler),
    )
    assert result.source == "gemini_image"
    assert result.used_gemini is True
    assert result.text == "Hemoglobin 10.2 g/dL 12.0 - 15.5\nTSH 2.1 mIU/L 0.4 - 4.0"


def test_gemini_handles_blurry_response():
    selected = validate_and_load_file("blurry.jpg", b"\xff\xd8\xff")

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "BLURRY"}]}}]},
        )

    with pytest.raises(ScanError, match="blurry"):
        extract_with_gemini(
            selected,
            api_key="demo-key",
            consent_given=True,
            client=_mock_client(handler),
        )


def test_resize_large_image_reduces_dimensions_and_never_logs_key(capsys):
    import io
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (3200, 2400), color=(240, 240, 240)).save(buf, format="PNG")
    big_png = buf.getvalue()

    resized, mime = resize_image_bytes(big_png, "image/png", max_dim=1600)
    assert mime == "image/jpeg"
    assert len(resized) < len(big_png)
    with Image.open(io.BytesIO(resized)) as out_img:
        assert max(out_img.size) <= 1600

    err = capsys.readouterr().err
    assert "Image resized:" in err


def test_gemini_logs_steps_without_key_or_report_text(capsys):
    selected = validate_and_load_file("report.png", b"\x89PNGfakepng")
    secret = "AIzaSecretDemoKey12345"

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": '{"status": "ok", "rows": [{"name": "Hemoglobin", "value": "10.2", "unit": "g/dL", "range": "12.0 - 15.5"}]}'}
                            ]
                        }
                    }
                ]
            },
        )

    extract_with_gemini(
        selected,
        api_key=secret,
        consent_given=True,
        client=_mock_client(handler),
    )
    err = capsys.readouterr().err
    assert "Consent check: consent_given=True" in err
    assert "Gemini request started:" in err
    assert "Gemini response received: status=200" in err
    assert secret not in err
    assert "Hemoglobin" not in err


def test_gemini_structured_json_with_range_bands_and_ignores_method():
    selected = validate_and_load_file("report.png", b"\x89PNGfakepng")

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                        '{"status": "ok", "rows": ['
                                        '{"name": "Method : Urease/Cobas Pure", "value": "", "unit": "", "reference_range": "", "range_bands": []},'
                                        '{"name": "SERUM UREA", "value": "52", "unit": "mg/dL", "reference_range": "15 - 45", "range_bands": []},'
                                        '{"name": "Total Cholesterol", "value": "218", "unit": "mg/dL", "reference_range": "", '
                                        '"range_bands": [{"label": "Desirable", "limits": "<200"}, {"label": "Borderline", "limits": "200-240"}, {"label": "High", "limits": ">240"}]}'
                                        "]}"
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
        )

    result = extract_with_gemini(
        selected,
        api_key="demo-key",
        consent_given=True,
        client=_mock_client(handler),
    )
    assert len(result.rows) == 2
    assert result.rows[0].name == "SERUM UREA"
    assert result.rows[0].value == "52"
    assert result.rows[1].name == "Total Cholesterol"
    assert len(result.rows[1].range_bands) == 3
    assert result.rows[1].range_bands[1].label == "Borderline"


def test_text_pdf_returns_structured_rows():
    pdf_bytes = _make_pdf_bytes("SERUM UREA 52 mg/dL 15 - 45 mg/dL")
    selected = validate_and_load_file("urea.pdf", pdf_bytes)
    result = extract_report_text(selected, api_key="", consent_given=False)
    assert result.source == "text_pdf"
    assert result.used_gemini is False
    assert len(result.rows) == 1
    assert result.rows[0].name == "SERUM UREA"
    assert result.rows[0].value == "52"


def test_gemini_handles_wrong_api_key():
    selected = validate_and_load_file("report.jpg", b"\xff\xd8\xff")

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400,
            json={"error": {"message": "API key not valid. Please pass a valid API key."}},
        )

    with pytest.raises(ScanError, match="Invalid Gemini API key"):
        extract_with_gemini(
            selected,
            api_key="bad-key",
            consent_given=True,
            client=_mock_client(handler),
        )


def test_gemini_handles_no_internet():
    selected = validate_and_load_file("report.jpg", b"\xff\xd8\xff")

    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Network unreachable", request=request)

    with pytest.raises(ScanError, match="No internet"):
        extract_with_gemini(
            selected,
            api_key="demo-key",
            consent_given=True,
            client=_mock_client(handler),
        )


def test_load_gemini_model_from_env_and_default(tmp_path, monkeypatch):
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    assert load_gemini_model(tmp_path / ".env") == DEFAULT_GEMINI_MODEL

    env_file = tmp_path / ".env"
    env_file.write_text("GEMINI_MODEL=gemini-3.1-flash-lite\n", encoding="utf-8")
    assert load_gemini_model(env_file) == "gemini-3.1-flash-lite"


def test_gemini_handles_404_model_not_found_and_logs_without_key(capsys):
    selected = validate_and_load_file("report.jpg", b"\xff\xd8\xff")
    secret = "super-secret-demo-key"

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            404,
            json={"error": {"message": f"Model not found (echo {secret})"}},
        )

    with pytest.raises(ScanError, match="not available"):
        extract_with_gemini(
            selected,
            api_key=secret,
            consent_given=True,
            model="bad-model-name",
            client=_mock_client(handler),
        )

    err = capsys.readouterr().err
    assert "HTTP 404" in err
    assert "bad-model-name" in err
    assert secret not in err
    assert "[REDACTED]" in err


def test_gemini_structured_json_response_formats_without_inventing():
    selected = validate_and_load_file("report.png", b"\x89PNGfakepng")

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                        '{"status": "ok", "rows": ['
                                        '{"name": "Lymphocytes", "value": "51", "unit": "%", "range": "20 - 40 %"},'
                                        '{"name": "Dengue NS1", "value": "Negative", "unit": "", "range": ""}'
                                        "]}"
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
        )

    result = extract_with_gemini(
        selected,
        api_key="demo-key",
        consent_given=True,
        client=_mock_client(handler),
    )
    assert result.text == "Lymphocytes 51 % 20 - 40 %\nDengue NS1 Negative"


def test_gemini_structured_json_blurry_status():
    selected = validate_and_load_file("blur.jpg", b"\xff\xd8\xff")

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": '{"status": "blurry", "rows": []}'}]}}]},
        )

    with pytest.raises(ScanError, match="blurry"):
        extract_with_gemini(
            selected,
            api_key="demo-key",
            consent_given=True,
            client=_mock_client(handler),
        )


def test_resize_large_image_reduces_dimensions_and_never_logs_key(capsys):
    import io
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (3200, 2400), color=(240, 240, 240)).save(buf, format="PNG")
    big_png = buf.getvalue()

    resized, mime = resize_image_bytes(big_png, "image/png", max_dim=1600)
    assert mime == "image/jpeg"
    assert len(resized) < len(big_png)
    with Image.open(io.BytesIO(resized)) as out_img:
        assert max(out_img.size) <= 1600

    err = capsys.readouterr().err
    assert "Image resized:" in err


def test_gemini_logs_steps_without_key_or_report_text(capsys):
    selected = validate_and_load_file("report.png", b"\x89PNGfakepng")
    secret = "AIzaSecretDemoKey12345"

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": '{"status": "ok", "rows": [{"name": "Hemoglobin", "value": "10.2", "unit": "g/dL", "range": "12.0 - 15.5"}]}'}
                            ]
                        }
                    }
                ]
            },
        )

    extract_with_gemini(
        selected,
        api_key=secret,
        consent_given=True,
        client=_mock_client(handler),
    )
    err = capsys.readouterr().err
    assert "Consent check: consent_given=True" in err
    assert "Gemini request started:" in err
    assert "Gemini response received: status=200" in err
    assert secret not in err
    assert "Hemoglobin" not in err


def test_gemini_structured_json_with_range_bands_and_ignores_method():
    selected = validate_and_load_file("report.png", b"\x89PNGfakepng")

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                        '{"status": "ok", "rows": ['
                                        '{"name": "Method : Urease/Cobas Pure", "value": "", "unit": "", "reference_range": "", "range_bands": []},'
                                        '{"name": "SERUM UREA", "value": "52", "unit": "mg/dL", "reference_range": "15 - 45", "range_bands": []},'
                                        '{"name": "Total Cholesterol", "value": "218", "unit": "mg/dL", "reference_range": "", '
                                        '"range_bands": [{"label": "Desirable", "limits": "<200"}, {"label": "Borderline", "limits": "200-240"}, {"label": "High", "limits": ">240"}]}'
                                        "]}"
                                    )
                                }
                            ]
                        }
                    }
                ]
            },
        )

    result = extract_with_gemini(
        selected,
        api_key="demo-key",
        consent_given=True,
        client=_mock_client(handler),
    )
    assert len(result.rows) == 2
    assert result.rows[0].name == "SERUM UREA"
    assert result.rows[0].value == "52"
    assert result.rows[1].name == "Total Cholesterol"
    assert len(result.rows[1].range_bands) == 3
    assert result.rows[1].range_bands[1].label == "Borderline"


def test_text_pdf_returns_structured_rows():
    pdf_bytes = _make_pdf_bytes("SERUM UREA 52 mg/dL 15 - 45 mg/dL")
    selected = validate_and_load_file("urea.pdf", pdf_bytes)
    result = extract_report_text(selected, api_key="", consent_given=False)
    assert result.source == "text_pdf"
    assert result.used_gemini is False
    assert len(result.rows) == 1
    assert result.rows[0].name == "SERUM UREA"
    assert result.rows[0].value == "52"


def test_gemini_handles_rate_limit():
    selected = validate_and_load_file("report.jpg", b"\xff\xd8\xff")

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": {"message": "Quota exceeded"}})

    with pytest.raises(ScanError, match="rate limit"):
        extract_with_gemini(
            selected,
            api_key="demo-key",
            consent_given=True,
            client=_mock_client(handler),
        )
