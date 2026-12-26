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
from typing import Literal

import httpx
from pypdf import PdfReader

MAX_FILE_SIZE_BYTES = 10 * 1024 * 1024  # 10 MB limit for mobile responsiveness & API safety
MIN_TEXT_PDF_CHARS = 25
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
    '{"status": "ok", "rows": [{"name": "...", "value": "...", "unit": "...", "range": "..."}]}\n'
    "Rules:\n"
    "- Copy ONLY what is clearly printed on the page.\n"
    "- NEVER guess, infer, estimate, or invent any missing value, unit, or reference range.\n"
    "- If a field is not printed on the page, leave it as an empty string \"\".\n"
    "- Preserve numbers, commas (including Indian commas like 1,25,000), flags, word results "
    "(e.g. Positive/Negative), and age/sex ranges exactly as printed.\n"
    "- Omit personal identifiers (patient name, ID, phone, address, doctor name).\n"
    "- If the whole image is too blurry, dark, or not a lab report, return:\n"
    '  {"status": "blurry", "rows": []}\n'
    "- Do not add commentary, markdown, or diagnoses."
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
    """Result of extracting text lines from an uploaded report."""

    text: str
    source: SourceKind
    used_gemini: bool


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


def _format_structured_rows(rows: list) -> str:
    """Format structured Gemini rows into clean editable lines without inventing missing fields."""
    lines: list[str] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        value = str(item.get("value") or "").strip()
        unit = str(item.get("unit") or "").strip()
        ref_range = str(item.get("range") or "").strip()
        parts = [p for p in (name, value, unit, ref_range) if p]
        if not parts:
            continue
        lines.append(" ".join(parts))
    return "\n".join(lines).strip()


def _parse_gemini_response_text(payload: dict) -> str:
    candidates = payload.get("candidates") or []
    if not candidates:
        raise ScanError(
            "No text could be read from this file. Try a clearer photo or type the lines manually."
        )
    parts = (candidates[0].get("content") or {}).get("parts") or []
    raw_text = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
    cleaned = _clean_gemini_output(raw_text)
    if not cleaned:
        return ""

    # Prefer structured JSON response from Gemini
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        return cleaned

    if isinstance(parsed, dict):
        if str(parsed.get("status", "")).lower() == "blurry":
            return "BLURRY"
        rows = parsed.get("rows")
        if isinstance(rows, list):
            return _format_structured_rows(rows)
    if isinstance(parsed, list):
        return _format_structured_rows(parsed)
    return cleaned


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

    resolved_model = (model or load_gemini_model()).strip() or DEFAULT_GEMINI_MODEL
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{resolved_model}:generateContent"
    encoded_data = base64.b64encode(file.data).decode("ascii")
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": _GEMINI_PROMPT},
                    {
                        "inline_data": {
                            "mime_type": file.mime_type,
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

    owns_client = client is None
    http_client = client or httpx.Client(timeout=timeout)
    try:
        response = http_client.post(url, json=payload, headers=headers)
    except httpx.TimeoutException as exc:
        raise ScanError(
            "The request timed out. Check your internet connection and try again."
        ) from exc
    except httpx.NetworkError as exc:
        raise ScanError(
            "No internet connection detected. Connect to the internet to scan with Gemini, "
            "or type the report lines manually."
        ) from exc
    finally:
        if owns_client:
            http_client.close()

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

    text = _parse_gemini_response_text(data)
    if not text or text.upper() == "BLURRY":
        raise ScanError(
            "The photo or scan looks too blurry or unreadable. "
            "Please retake it in good lighting, hold steady, or type the lines manually."
        )

    source: SourceKind = "gemini_scanned_pdf" if file.is_pdf else "gemini_image"
    return ExtractionResult(text=text, source=source, used_gemini=True)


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
            return ExtractionResult(
                text=pdf_text,
                source="text_pdf",
                used_gemini=False,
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
