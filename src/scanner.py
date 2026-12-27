"""Report scanning helpers: local text-PDF extraction and Gemini Vision API extraction.

Safety rules:
- Never hardcode, persist, or log API keys.
- Require explicit user consent before sending any image or scanned PDF to Google.
- Instruct Gemini strictly to copy visible values only and never guess unreadable values.
- Never use Tesseract or external native binaries.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import io
import json
import os
from pathlib import Path
import sys
import time
from typing import Literal

import httpx
from pypdf import PdfReader

from labs import RangeBand, StructuredLabRow, is_metadata_line, parse_lab_text_to_rows

try:
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover - optional fallback if Pillow is absent
    Image = None  # type: ignore[assignment]
    ImageOps = None  # type: ignore[assignment]

MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB limit for mobile responsiveness & API safety
MAX_IMAGE_DIMENSION = 1600
MIN_TEXT_PDF_CHARS = 25
def log_step(step: str) -> None:
    """Log a non-sensitive workflow step to stderr without ever logging keys or report text."""
    print(f"[MedMate] {step}", file=sys.stderr, flush=True)


def resize_image_bytes(
    data: bytes,
    mime_type: str,
    max_dim: int = MAX_IMAGE_DIMENSION,
) -> tuple[bytes, str]:
    """Downscale large images before sending to Gemini to keep mobile requests fast."""
    if Image is None or ImageOps is None or not mime_type.startswith("image/"):
        return data, mime_type
    try:
        with Image.open(io.BytesIO(data)) as opened:
            img = ImageOps.exif_transpose(opened)
            width, height = img.size
            if max(width, height) <= max_dim and len(data) <= 1_500_000:
                return data, mime_type
            img.thumbnail((max_dim, max_dim))
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            out = io.BytesIO()
            img.save(out, format="JPEG", quality=85, optimize=True)
            resized = out.getvalue()
            if len(resized) < len(data):
                log_step(f"Image resized: {len(data)} bytes -> {len(resized)} bytes")
                return resized, "image/jpeg"
    except Exception:
        # Keep original bytes if image decoding/resizing is unsupported (e.g. minimal test stubs)
        return data, mime_type
    return data, mime_type
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"


def _read_env_var(name: str, env_path: Path | None = None) -> str:
    """Read a single key from a .env file (or environment) without printing or logging it."""
    target = env_path if env_path is not None else DEFAULT_ENV_PATH
    if target.is_file():
        try:
            for raw_line in target.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[7:].strip()
                if "=" not in line:
                    continue
                key, value = line.split("=", 1)
                if key.strip() != name:
                    continue
                cleaned = value.strip()
                if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
                    cleaned = cleaned[1:-1]
                return cleaned.strip()
        except OSError:
            return ""
    return os.environ.get(name, "").strip()


def load_gemini_api_key(env_path: Path | None = None) -> str:
    """Load GEMINI_API_KEY from a .env file (or environment) without printing or logging it."""
    return _read_env_var("GEMINI_API_KEY", env_path)


def load_gemini_model(env_path: Path | None = None) -> str:
    """Load GEMINI_MODEL from a .env file (or environment), defaulting to gemini-3.5-flash-lite."""
    return _read_env_var("GEMINI_MODEL", env_path) or DEFAULT_GEMINI_MODEL

SUPPORTED_EXTENSIONS: dict[str, str] = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".pdf": "application/pdf",
}

SourceKind = Literal["text_pdf", "gemini_image", "gemini_scanned_pdf"]

_GEMINI_PROMPT = (
    "Transcribe a medical lab report image or scanned PDF into JSON.\n"
    "Return a JSON object with this exact shape:\n"
    '{"status": "ok", "rows": ['
    '{"name": "...", "value": "...", "unit": "...", "reference_range": "...", '
    '"range_bands": [{"label": "...", "limits": "..."}]}]}\n'
    "Rules:\n"
    "- Produce ONE object per lab test. Join a test's name, value, unit, and range even when they span multiple lines.\n"
    "- NEVER treat 'Method:', 'Instrument:', 'Specimen:', 'Sample:', 'Remark:', or patient header lines as tests.\n"
    "- Copy ONLY what is clearly printed on the page.\n"
    "- NEVER guess, infer, estimate, or invent any missing value, unit, or reference range.\n"
    "- If a field is not printed, leave it as \"\" (or [] for range_bands).\n"
    "- For banded ranges (e.g. Desirable <200 / Borderline 200-240 / High >240), put each band in range_bands "
    "with its exact printed label and limits, and leave reference_range as \"\".\n"
    "- Preserve numbers, commas (including Indian commas like 1,25,000), word results (Positive/Negative), "
    "and age/sex ranges exactly as printed.\n"
    "- Omit personal identifiers (patient name, ID, phone, address, doctor name).\n"
    "- If the whole image is too blurry, dark, or not a lab report, return:\n"
    '  {"status": "blurry", "rows": []}\n'
    "- Do not calculate High/Low/Normal, and do not add commentary, markdown, or diagnoses."
)


class ScanError(Exception):
    """User-facing error raised during report validation or text extraction."""


@dataclass(frozen=True)
class SelectedReportFile:
    """In-memory representation of a selected report image or PDF."""

    name: str
    data: bytes
    mime_type: str
    page_count: int | None = None

    @property
    def is_pdf(self) -> bool:
        return self.mime_type == "application/pdf"

    @property
    def is_image(self) -> bool:
        return self.mime_type.startswith("image/")

    @property
    def size_label(self) -> str:
        kb = len(self.data) / 1024
        if kb >= 1024:
            return f"{kb / 1024:.1f} MB"
        return f"{max(1, round(kb))} KB"


@dataclass(frozen=True)
class ExtractionResult:
    """Result of extracting text lines and structured rows from an uploaded report."""

    text: str
    source: SourceKind
    used_gemini: bool
    rows: tuple[StructuredLabRow, ...] = ()
    unreadable: tuple[str, ...] = ()


def validate_and_load_file(
    file_name: str,
    data: bytes | None,
    max_bytes: int = MAX_FILE_SIZE_BYTES,
) -> SelectedReportFile:
    """Validate file extension, size, and PDF readability before previewing or scanning."""
    ext = Path(file_name).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ScanError(
            f"Unsupported file type '{ext or 'unknown'}'. "
            "Please upload a JPG, PNG, or PDF file."
        )

    if not data:
        raise ScanError(
            "Could not read the selected file (no data returned). "
            "Please try selecting it again or type the lines manually."
        )

    if len(data) > max_bytes:
        limit_mb = max_bytes / (1024 * 1024)
        actual_mb = len(data) / (1024 * 1024)
        raise ScanError(
            f"File is too large ({actual_mb:.1f} MB). "
            f"Please choose a file smaller than {limit_mb:.0f} MB."
        )

    mime_type = SUPPORTED_EXTENSIONS[ext]
    page_count: int | None = None
    if mime_type == "application/pdf":
        try:
            reader = PdfReader(io.BytesIO(data))
            page_count = len(reader.pages)
        except Exception as exc:
            raise ScanError(
                "Could not open this PDF. It may be corrupted or password-protected."
            ) from exc

    return SelectedReportFile(
        name=file_name,
        data=data,
        mime_type=mime_type,
        page_count=page_count,
    )


def extract_text_from_pdf(data: bytes) -> str:
    """Extract embedded text from a PDF using pypdf."""
    try:
        reader = PdfReader(io.BytesIO(data))
    except Exception as exc:
        raise ScanError(
            "Could not read this PDF. It may be corrupted or password-protected."
        ) from exc

    pages_text: list[str] = []
    for page in reader.pages:
        extracted = page.extract_text() or ""
        if extracted.strip():
            pages_text.append(extracted.strip())
    return "\n".join(pages_text).strip()


def _clean_gemini_output(raw_text: str) -> str:
    lines: list[str] = []
    for line in raw_text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("```"):
            continue
        lines.append(stripped)
    return "\n".join(lines).strip()


def _parse_structured_rows(rows: list) -> list[StructuredLabRow]:
    """Convert raw Gemini JSON row dicts into StructuredLabRow objects without inventing fields."""
    parsed_rows: list[StructuredLabRow] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name or is_metadata_line(name):
            continue
        value = str(item.get("value") or "").strip()
        unit = str(item.get("unit") or "").strip()
        ref_range = str(item.get("reference_range") or item.get("range") or "").strip()

        bands_list: list[RangeBand] = []
        raw_bands = item.get("range_bands")
        if isinstance(raw_bands, list):
            for band in raw_bands:
                if not isinstance(band, dict):
                    continue
                label = str(band.get("label") or "").strip()
                limits = str(band.get("limits") or "").strip()
                if label or limits:
                    bands_list.append(RangeBand(label=label, limits=limits))

        parsed_rows.append(
            StructuredLabRow(
                name=name,
                value=value,
                unit=unit,
                reference_range=ref_range,
                range_bands=tuple(bands_list),
            )
        )
    return parsed_rows


def _format_structured_rows(rows: list) -> str:
    """Format structured Gemini rows into clean editable lines without inventing missing fields."""
    structured = _parse_structured_rows(rows)
    return "\n".join(r.to_line() for r in structured if r.to_line()).strip()


def _parse_gemini_payload(payload: dict) -> tuple[str, list[StructuredLabRow]]:
    candidates = payload.get("candidates") or []
    if not candidates:
        raise ScanError(
            "No text could be read from this file. Try a clearer photo or type the lines manually."
        )
    parts = (candidates[0].get("content") or {}).get("parts") or []
    raw_text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
    cleaned = _clean_gemini_output(raw_text)
    if not cleaned:
        return "", []

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        rows, _ = parse_lab_text_to_rows(cleaned)
        return cleaned, rows

    if isinstance(parsed, dict):
        if str(parsed.get("status", "")).lower() == "blurry":
            return "BLURRY", []
        raw_rows = parsed.get("rows")
        if isinstance(raw_rows, list):
            structured = _parse_structured_rows(raw_rows)
            text = "\n".join(r.to_line() for r in structured if r.to_line()).strip()
            return text, structured
    if isinstance(parsed, list):
        structured = _parse_structured_rows(parsed)
        text = "\n".join(r.to_line() for r in structured if r.to_line()).strip()
        return text, structured
    rows, _ = parse_lab_text_to_rows(cleaned)
    return cleaned, rows


def _parse_gemini_response_text(payload: dict) -> str:
    text, _ = _parse_gemini_payload(payload)
    return text


def _log_gemini_error(status_code: int, model: str, err_msg: str, api_key: str) -> None:
    """Print Google's error message to the terminal without ever revealing the API key."""
    safe_msg = err_msg.replace(api_key, "[REDACTED]") if api_key else err_msg
    print(
        f"[MedMate] Gemini API error HTTP {status_code} (model={model}): {safe_msg}",
        file=sys.stderr,
    )


def extract_with_gemini(
    file: SelectedReportFile,
    *,
    api_key: str,
    consent_given: bool,
    model: str | None = None,
    timeout: float = 45.0,
    client: httpx.Client | None = None,
) -> ExtractionResult:
    """Send an image or scanned PDF to the Gemini API after checking consent and API key."""
    log_step(f"Consent check: consent_given={consent_given}")
    if not consent_given:
        raise ScanError(
            "Please tick the consent box to agree before sending this file to Google's Gemini API."
        )

    cleaned_key = api_key.strip()
    if not cleaned_key:
        raise ScanError(
            "GEMINI_API_KEY is missing. Add it to the .env file in the project folder "
            "to read photos or scanned PDFs, or type the report lines manually."
        )

    send_bytes, send_mime = resize_image_bytes(file.data, file.mime_type)
    resolved_model = (model or load_gemini_model()).strip() or DEFAULT_GEMINI_MODEL
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{resolved_model}:generateContent"
    encoded_data = base64.b64encode(send_bytes).decode("ascii")
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": _GEMINI_PROMPT},
                    {
                        "inline_data": {
                            "mime_type": send_mime,
                            "data": encoded_data,
                        }
                    },
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
        },
    }
    headers = {
        "Content-Type": "application/json",
        "x-goog-api-key": cleaned_key,
    }

    log_step(
        f"Gemini request started: model={resolved_model}, mime={send_mime}, bytes={len(send_bytes)}"
    )
    t0 = time.monotonic()
    owns_client = client is None
    http_client = client or httpx.Client(timeout=timeout)
    try:
        response = http_client.post(url, json=payload, headers=headers)
    except httpx.TimeoutException as exc:
        log_step(f"Gemini request timed out after {time.monotonic() - t0:.1f}s")
        raise ScanError(
            "The request timed out. Check your internet connection and try again."
        ) from exc
    except httpx.NetworkError as exc:
        log_step(f"Gemini network error after {time.monotonic() - t0:.1f}s")
        raise ScanError(
            "No internet connection detected. Connect to the internet to scan with Gemini, "
            "or type the report lines manually."
        ) from exc
    finally:
        if owns_client:
            http_client.close()

    log_step(
        f"Gemini response received: status={response.status_code}, elapsed={time.monotonic() - t0:.2f}s"
    )

    if response.status_code >= 400:
        err_msg = ""
        try:
            err_msg = (response.json().get("error") or {}).get("message", "")
        except Exception:
            pass
        _log_gemini_error(response.status_code, resolved_model, err_msg or response.text[:300], cleaned_key)

    if response.status_code == 404:
        raise ScanError(
            f"The configured Gemini model ('{resolved_model}') is not available. "
            "Check GEMINI_MODEL in your .env file, or type the report lines manually."
        )
    if response.status_code in (400, 401, 403):
        err_msg = ""
        try:
            err_msg = (response.json().get("error") or {}).get("message", "")
        except Exception:
            pass
        if "api key" in err_msg.lower() or "api_key" in err_msg.lower() or response.status_code in (401, 403):
            raise ScanError(
                "Invalid Gemini API key or permission denied. Check your key and try again."
            )
        raise ScanError(
            "Gemini could not process this file. "
            "Try a smaller or clearer file, or type the lines manually."
        )
    if response.status_code == 429:
        raise ScanError(
            "Gemini API rate limit reached. Wait a moment and try again, or type the lines manually."
        )
    if response.status_code >= 500:
        raise ScanError(
            "Google's Gemini service is temporarily unavailable. Try again shortly or type manually."
        )
    if response.status_code >= 400:
        raise ScanError(
            f"Unexpected error from Gemini (HTTP {response.status_code}). "
            "You can still type the report lines manually."
        )

    try:
        data = response.json()
    except ValueError as exc:
        raise ScanError(
            "Received an unexpected response from Gemini. Please try again."
        ) from exc

    text, structured_rows = _parse_gemini_payload(data)
    if not text or text.upper() == "BLURRY":
        raise ScanError(
            "The photo or scan looks too blurry or unreadable. "
            "Please retake it in good lighting, hold steady, or type the lines manually."
        )

    source: SourceKind = "gemini_scanned_pdf" if file.is_pdf else "gemini_image"
    return ExtractionResult(
        text=text,
        source=source,
        used_gemini=True,
        rows=tuple(structured_rows),
    )


def extract_report_text(
    file: SelectedReportFile,
    *,
    api_key: str | None = None,
    consent_given: bool = False,
    model: str | None = None,
    client: httpx.Client | None = None,
) -> ExtractionResult:
    """Extract text locally for text PDFs; use Gemini API for photos and scanned PDFs."""
    if file.is_pdf:
        pdf_text = extract_text_from_pdf(file.data)
        if len(pdf_text) >= MIN_TEXT_PDF_CHARS:
            pdf_rows, pdf_unreadable = parse_lab_text_to_rows(pdf_text)
            display_text = (
                "\n".join(r.to_line() for r in pdf_rows if r.to_line()).strip()
                if pdf_rows
                else pdf_text
            )
            return ExtractionResult(
                text=display_text,
                source="text_pdf",
                used_gemini=False,
                rows=tuple(pdf_rows),
                unreadable=tuple(pdf_unreadable),
            )
    resolved_key = load_gemini_api_key() if api_key is None else api_key
    resolved_model = load_gemini_model() if model is None else model
    return extract_with_gemini(
        file,
        api_key=resolved_key,
        consent_given=consent_given,
        model=resolved_model,
        client=client,
    )
