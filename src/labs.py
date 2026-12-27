"""Lab report parser and structured evaluator.

Uses only the reference range or range bands printed on the report.
Never treats "Method:" / instrument / metadata lines as tests.
Never diagnoses, converts units silently, or invents missing values or ranges.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Literal

Status = Literal["Low", "High", "In range", "Borderline", "Word result", "Check range", "Check units"]

SAMPLE_LAB_REPORT = """Hemoglobin 10.2 g/dL 12.0 - 15.5
Fasting Glucose 112 mg/dL 70 - 99
Total Cholesterol 218 mg/dL Desirable <200 | Borderline 200-240 | High >240
HDL Cholesterol 36 mg/dL > 40
WBC 12,400 /uL 4,000 - 11,000
TSH 2.1 mIU/L 0.4 - 4.0
Vitamin D 18 ng/mL 30 - 100
Patient Name: Jane Doe
"""

# Supports both western commas (12,400 / 1,250,000) and Indian commas (1,25,000 / 12,34,567)
_NUMBER_RE = r"\d+(?:,\d+)*(?:\.\d+)?"

# Metadata lines that must NEVER be treated as lab tests
_METADATA_LINE_RE = re.compile(
    r"^\s*(?:"
    r"method\b|methodology\b|instrument\b|analyzer\b|analyser\b|"
    r"sample(?:\s+type)?\b|specimen\b|technique\b|principle\b|"
    r"remark(?:s)?\b|comment(?:s)?\b|note(?:s)?\b|interpretation\b|"
    r"patient\s+name\b|name\s*:|age\s*:|sex\s*:|gender\s*:|"
    r"referred\s+by\b|collected\s+on\b|reported\s+on\b|lab\s+no\b|uhid\b|barcode\b|"
    r"page\s+\d+|end\s+of\s+report"
    r")\s*[:\-]?",
    re.IGNORECASE,
)

# Banded range line, e.g. "Desirable <200", "Borderline 200-240", "High >240", "Optimal: < 100"
_BAND_LABEL_WORDS = (
    r"borderline\s+high|borderline\s+low|very\s+high|very\s+low|above\s+optimal|"
    r"near\s+optimal|low\s+risk|moderate\s+risk|high\s+risk|critical\s+high|critical\s+low|"
    r"desirable|borderline|optimal|acceptable|ideal|sufficient|insufficient|deficient|"
    r"elevated|moderate|normal|excess|equivocal|high|low|risk"
)

_BAND_ITEM_RE = re.compile(
    rf"^(?P<label>{_BAND_LABEL_WORDS})\s*[:\-]?\s*"
    rf"(?P<limits>(?:up\s*to|<=|>=|<|>|≤|≥)\s*{_NUMBER_RE}|{_NUMBER_RE}\s*(?:[-–—]|to)\s*{_NUMBER_RE})"
    rf"(?:\s*(?P<unit>[/%A-Za-zµμ][A-Za-z0-9µμ/^.%-]*))?\s*$",
    re.IGNORECASE,
)

_INLINE_FIRST_BAND_RE = re.compile(
    rf"^(?P<head>.+?)\s+(?P<first_band>(?:{_BAND_LABEL_WORDS})\s*[:\-]?\s*(?:(?:up\s*to|<=|>=|<|>|≤|≥)\s*{_NUMBER_RE}|{_NUMBER_RE}\s*(?:[-–—]|to)\s*{_NUMBER_RE})(?:\s*[/%A-Za-zµμ][A-Za-z0-9µμ/^.%-]*)?)$",
    re.IGNORECASE,
)

# Flag markers printed next to values or at line ends (H, L, *)
_FLAG_TOKEN_RE = r"(?:\*+|\b(?:H|L)\b)"

# Age/sex dependent range indicators
_CONDITIONAL_RANGE_RE = re.compile(
    r"\b(?:male|female|men|women|adult|adults|child|children|pediatric|newborn|infant|pregnant|trimester|years?|yrs?|age|sex|m\s*:|f\s*:)\b",
    re.IGNORECASE,
)

# Common word-based lab results (non-numeric)
_WORD_RESULT_RE = re.compile(
    r"^(?P<name>[A-Za-z][A-Za-z0-9 ()/.,-]*?)\s+"
    r"(?P<value>non[- ]?reactive|reactive|not\s+detected|detected|positive|negative|absent|present|trace|nil|normal|abnormal|borderline|equivocal|indeterminate|clear|turbid|cloudy|pale\s+yellow|yellow|amber|straw)"
    r"(?:\s+(?P<rest>.*))?$",
    re.IGNORECASE,
)

# Matches a reference range at the end of a line, optionally followed by a unit and flag.
_RANGE_END_RE = re.compile(
    rf"(?P<range>"
    rf"(?:up\s*to|<=|>=|<|>|≤|≥)\s*(?P<bound>{_NUMBER_RE})"
    rf"|"
    rf"(?P<low>{_NUMBER_RE})\s*(?:[-–—]|to)\s*(?P<high>{_NUMBER_RE})"
    rf")"
    rf"(?:\s*(?P<range_unit>[/%A-Za-zµμ][A-Za-z0-9µμ/^.%-]*))?"
    rf"(?:\s*(?:{_FLAG_TOKEN_RE}))?\s*$",
    re.IGNORECASE,
)

# Matches "<name> <value> [flag] [unit]" before the reference range (or standalone value line).
_HEAD_RE = re.compile(
    rf"^(?P<name>.*?)\s+(?P<value>{_NUMBER_RE})"
    rf"(?:\s*(?P<flag>{_FLAG_TOKEN_RE}))?"
    rf"(?:\s*(?P<unit>[/%A-Za-zµμ][A-Za-z0-9µμ/^.%-]*))?"
    rf"(?:\s*(?:{_FLAG_TOKEN_RE}))?\s*$",
    re.IGNORECASE,
)

# Continuation line that looks like part of a multi-line reference range
_CONTINUATION_RE = re.compile(
    rf"^(?:male|female|men|women|adult|child|m\s*:|f\s*:|age\b|ref(?:erence)?\s*range|normal|below|above|upto|up\s*to|desirable|borderline|optimal|near\s+optimal|very\s+high|high|low|moderate|elevated|insufficient|deficient|sufficient|[<>≤≥\d])",
    re.IGNORECASE,
)

# Matches a standalone numeric range line like "15 - 45 mg/dL" or "15 - 45"
_PURE_RANGE_RE = re.compile(
    rf"^(?P<range>"
    rf"(?:up\s*to|<=|>=|<|>|≤|≥)\s*(?P<bound>{_NUMBER_RE})"
    rf"|"
    rf"(?P<low>{_NUMBER_RE})\s*(?:[-–—]|to)\s*(?P<high>{_NUMBER_RE})"
    rf")"
    rf"(?:\s*(?P<range_unit>[/%A-Za-zµμ][A-Za-z0-9µμ/^.%-]*))?\s*$",
    re.IGNORECASE,
)

_BAND_LIMIT_RE = re.compile(
    rf"^(?P<op>less\s+than|more\s+than|up\s*to|below|under|above|<=|>=|<|>|≤|≥)\s*(?P<bound>{_NUMBER_RE})"
    rf"(?:\s*[/%A-Za-zµμ][A-Za-z0-9µμ/^.%-]*)?\s*$"
    rf"|^(?P<low>{_NUMBER_RE})\s*(?:[-–—]|to)\s*(?P<high>{_NUMBER_RE})"
    rf"(?:\s*[/%A-Za-zµμ][A-Za-z0-9µμ/^.%-]*)?\s*$",
    re.IGNORECASE,
)

# Matches standalone "<value> [unit]" line when name is on the previous line
_PURE_VALUE_RE = re.compile(
    rf"^(?P<value>{_NUMBER_RE})"
    rf"(?:\s*(?P<flag>{_FLAG_TOKEN_RE}))?"
    rf"(?:\s*(?P<unit>[/%A-Za-zµμ][A-Za-z0-9µμ/^.%-]*))?"
    rf"(?:\s*(?:{_FLAG_TOKEN_RE}))?\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class RangeBand:
    """One labeled reference band printed on a report (e.g. Borderline: 200-240)."""

    label: str
    limits: str


@dataclass(frozen=True)
class StructuredLabRow:
    """Structured representation of a single lab test row before evaluation."""

    name: str
    value: str = ""
    unit: str = ""
    reference_range: str = ""
    range_bands: tuple[RangeBand, ...] = ()

    def to_line(self) -> str:
        """Format back to a single readable editable line."""
        parts = [p for p in (self.name.strip(), self.value.strip(), self.unit.strip()) if p]
        if self.range_bands:
            bands_str = " | ".join(f"{b.label} {b.limits}".strip() for b in self.range_bands if b.label or b.limits)
            if bands_str:
                parts.append(bands_str)
        elif self.reference_range.strip():
            parts.append(self.reference_range.strip())
        return " ".join(parts)


@dataclass(frozen=True)
class LabResult:
    """A single evaluated lab test result."""

    raw: str
    name: str
    value: float | None
    value_text: str
    unit: str
    range_text: str
    status: Status
    explanation: str
    doctor_question: str | None
    status_reason: str | None = None
    band_label: str | None = None


@dataclass(frozen=True)
class LabReport:
    """Parsed lab report containing matched results and unreadable lines."""

    results: list[LabResult]
    unreadable: list[str]
    rows: list[StructuredLabRow] = field(default_factory=list)


def is_metadata_line(line: str) -> bool:
    """Return True for Method/Instrument/Patient metadata lines that are never lab tests."""
    stripped = line.strip()
    if not stripped:
        return True
    return bool(_METADATA_LINE_RE.match(stripped))


def _to_float(num_text: str) -> float:
    return float(num_text.replace(",", ""))


def _normalize_unit(unit: str) -> str:
    """Normalize unit text for equality check only — never converts between units."""
    cleaned = re.sub(r"\s+", "", unit.strip().lower())
    cleaned = cleaned.replace("µ", "u").replace("μ", "u")
    cleaned = cleaned.replace("gm/", "g/")
    return cleaned


def _split_table_columns(line: str) -> list[str]:
    """Split table-like rows separated by tabs or 2+ spaces."""
    if "\t" in line:
        return [c.strip() for c in line.split("\t") if c.strip()]
    return [c.strip() for c in re.split(r"\s{2,}", line.strip()) if c.strip()]


def _parse_band_item(text: str) -> RangeBand | None:
    """Parse a single band like 'Desirable <200' or 'Borderline 200-240'."""
    m = _BAND_ITEM_RE.match(text.strip())
    if not m:
        return None
    label = m.group("label").strip(" :-|")
    limits = m.group("limits").strip()
    if not label or not limits:
        return None
    # Guard against matching metadata or ordinary test lines as a band label
    if is_metadata_line(label):
        return None
    return RangeBand(label=label, limits=limits)


def _extract_inline_bands(text: str) -> tuple[str, tuple[RangeBand, ...]]:
    """Extract inline pipe/semicolon-separated bands from a line if present."""
    if "|" not in text and ";" not in text:
        return text, ()
    parts = [p.strip() for p in re.split(r"[|;]", text) if p.strip()]
    if len(parts) < 2:
        return text, ()

    bands: list[RangeBand] = []
    head = ""
    first_match = _INLINE_FIRST_BAND_RE.match(parts[0])
    if first_match:
        first_band = _parse_band_item(first_match.group("first_band"))
        if first_band is not None:
            head = first_match.group("head").strip()
            bands.append(first_band)
            remaining = parts[1:]
        else:
            return text, ()
    else:
        head = parts[0]
        remaining = parts[1:]

    for part in remaining:
        band = _parse_band_item(part)
        if band is None:
            return text, ()
        bands.append(band)

    if len(bands) >= 2 and head:
        return head, tuple(bands)
    return text, ()


def _value_in_limit(value: float, limits: str) -> bool | None:
    cleaned = limits.strip()
    m = _BAND_LIMIT_RE.match(cleaned)
    if not m:
        return None
    op = m.group("op")
    if op is not None:
        bound = _to_float(m.group("bound"))
        op_norm = re.sub(r"\s+", "", op.lower())
        if op_norm in ("<", "lessthan", "below", "under"):
            return value < bound
        if op_norm in ("<=", "≤", "upto"):
            return value <= bound
        if op_norm in (">", "morethan", "above"):
            return value > bound
        if op_norm in (">=", "≥"):
            return value >= bound
        return None
    low = _to_float(m.group("low"))
    high = _to_float(m.group("high"))
    if low > high:
        return None
    return low <= value <= high


def _map_band_label_to_status(label: str) -> Status:
    lowered = label.strip().lower()
    if "borderline" in lowered or "equivocal" in lowered:
        return "Borderline"
    if any(w in lowered for w in ("desirable", "optimal", "normal", "ideal", "sufficient", "negative")):
        return "In range"
    if any(w in lowered for w in ("high", "elevated", "excess", "above", "critical high")):
        return "High"
    if any(w in lowered for w in ("low", "deficient", "insufficient", "below", "critical low")):
        return "Low"
    return "Check range"


def evaluate_band_status(value: float, bands: tuple[RangeBand, ...]) -> tuple[Status, str | None, str | None]:
    """Evaluate a numeric value against printed labeled bands.

    Returns (status, matched_label, reason_if_ambiguous).
    """
    matched: list[RangeBand] = []
    for band in bands:
        limits = band.limits.strip()
        label = band.label.strip()
        # Handle Gemini rows where the limit was included inside label (e.g. label="Optimal <100", limits="")
        if not limits and label:
            re_parsed = _parse_band_item(label)
            if re_parsed is not None:
                label, limits = re_parsed.label, re_parsed.limits
        in_band = _value_in_limit(value, limits)
        if in_band is True:
            matched.append(RangeBand(label=label, limits=limits))

    if len(matched) == 1:
        label = matched[0].label
        status = _map_band_label_to_status(label)
        if status == "Check range":
            return status, label, f"Matched printed band '{label}' ({matched[0].limits}); check your report."
        return status, label, None
    if len(matched) > 1:
        labels = ", ".join(b.label for b in matched)
        return "Check range", None, f"Value matches overlapping bands ({labels}). Please check your report."
    return "Check range", None, "Value does not match any listed range band."


def _evaluate_numeric_status(
    value: float,
    raw_range: str,
    bound_text: str | None,
    low_text: str | None,
    high_text: str | None,
) -> Status | None:
    if bound_text is not None:
        bound = _to_float(bound_text)
        op_match = re.match(r"^(up\s*to|<=|>=|<|>|≤|≥)", raw_range, re.IGNORECASE)
        if not op_match:
            return None
        op = re.sub(r"\s+", "", op_match.group(1).lower())
        if op == "<":
            return "In range" if value < bound else "High"
        if op in ("<=", "≤", "upto"):
            return "In range" if value <= bound else "High"
        if op == ">":
            return "In range" if value > bound else "Low"
        if op in (">=", "≥"):
            return "In range" if value >= bound else "Low"
        return None

    if low_text is None or high_text is None:
        return None
    low = _to_float(low_text)
    high = _to_float(high_text)
    if low > high:
        return None
    if value < low:
        return "Low"
    if value > high:
        return "High"
    return "In range"


def evaluate_structured_row(row: StructuredLabRow) -> LabResult:
    """Evaluate a StructuredLabRow in Python (never using AI) into a LabResult."""
    name = row.name.strip()
    val_text = row.value.strip()
    unit = row.unit.strip()
    ref_range = row.reference_range.strip()
    raw = row.to_line()

    # Determine display range text
    if row.range_bands:
        range_text = " | ".join(f"{b.label} {b.limits}".strip() for b in row.range_bands)
    else:
        range_text = ref_range or "Not listed"

    if not name:
        return LabResult(
            raw=raw,
            name="Unknown test",
            value=None,
            value_text=val_text,
            unit=unit,
            range_text=range_text,
            status="Check range",
            explanation="Test name is missing.",
            doctor_question=None,
            status_reason="Test name is missing.",
        )

    if not val_text:
        return LabResult(
            raw=raw,
            name=name,
            value=None,
            value_text="",
            unit=unit,
            range_text=range_text,
            status="Check range",
            explanation="Result value is missing.",
            doctor_question=None,
            status_reason="Result value is missing.",
        )

    # Check if value is numeric (strip optional trailing H/L/* flag)
    val_clean = re.sub(rf"\s*{_FLAG_TOKEN_RE}\s*$", "", val_text, flags=re.IGNORECASE).strip()
    if not re.fullmatch(_NUMBER_RE, val_clean):
        return LabResult(
            raw=raw,
            name=name,
            value=None,
            value_text=val_text,
            unit=unit,
            range_text=range_text,
            status="Word result",
            explanation=f"Reported as '{val_text}'.",
            doctor_question=f"Could you explain what my {name} result ('{val_text}') means for me?",
            status_reason="Result is in words rather than a number.",
        )

    value = _to_float(val_clean)

    # 1. Banded ranges (e.g. Desirable <200 | Borderline 200-240 | High >240)
    if row.range_bands:
        status, band_label, reason = evaluate_band_status(value, row.range_bands)
        question = (
            None
            if status == "In range"
            else f"Could you explain my {name} result ({val_clean} {unit})?"
        )
        return LabResult(
            raw=raw,
            name=name,
            value=value,
            value_text=val_clean,
            unit=unit,
            range_text=range_text,
            status=status,
            explanation=f"Compared against printed bands: {range_text}.",
            doctor_question=question,
            status_reason=reason,
            band_label=band_label,
        )

    # 2. Missing reference range
    if not ref_range:
        return LabResult(
            raw=raw,
            name=name,
            value=value,
            value_text=val_clean,
            unit=unit,
            range_text="Not listed",
            status="Check range",
            explanation="No reference range was listed on the report.",
            doctor_question=f"Which reference range applies to my {name} result ({val_clean} {unit})?",
            status_reason="Reference range is missing.",
        )

    # 3. Age/sex dependent range
    if _CONDITIONAL_RANGE_RE.search(ref_range):
        return LabResult(
            raw=raw,
            name=name,
            value=value,
            value_text=val_clean,
            unit=unit,
            range_text=ref_range,
            status="Check range",
            explanation="This reference range depends on age or sex.",
            doctor_question=f"Which reference range applies to my {name} result ({val_clean} {unit})?",
            status_reason="Reference range depends on age or sex.",
        )

    # 4. Standard numeric range (single bound or low-high)
    rm = _RANGE_END_RE.match(ref_range)
    if not rm:
        return LabResult(
            raw=raw,
            name=name,
            value=value,
            value_text=val_clean,
            unit=unit,
            range_text=ref_range,
            status="Check range",
            explanation="Could not interpret the reference range format.",
            doctor_question=f"Could you check my {name} result ({val_clean} {unit}) against '{ref_range}'?",
            status_reason="Reference range format is ambiguous.",
        )

    range_unit = (rm.group("range_unit") or "").strip()
    if unit and range_unit and _normalize_unit(unit) != _normalize_unit(range_unit):
        return LabResult(
            raw=raw,
            name=name,
            value=value,
            value_text=val_clean,
            unit=unit,
            range_text=ref_range,
            status="Check units",
            explanation=(
                f"The result unit ('{unit}') differs from the range unit ('{range_unit}'), "
                "so MedMate did not convert or assign a status."
            ),
            doctor_question=f"Could you check my {name} result ({val_clean} {unit}) against '{ref_range}'?",
            status_reason=f"Result unit '{unit}' differs from range unit '{range_unit}'.",
        )

    display_unit = unit or range_unit
    raw_range = rm.group("range").strip()
    status = _evaluate_numeric_status(
        value,
        raw_range,
        rm.group("bound"),
        rm.group("low"),
        rm.group("high"),
    )
    if status is None:
        return LabResult(
            raw=raw,
            name=name,
            value=value,
            value_text=val_clean,
            unit=display_unit,
            range_text=ref_range,
            status="Check range",
            explanation="Could not compare the value against the printed range.",
            doctor_question=f"Could you check my {name} result ({val_clean} {display_unit})?",
            status_reason="Reference range bounds are invalid or reversed.",
        )

    question = None if status == "In range" else f"Could you explain my {name} result ({val_clean} {display_unit})?"
    return LabResult(
        raw=raw,
        name=name,
        value=value,
        value_text=val_clean,
        unit=display_unit,
        range_text=ref_range,
        status=status,
        explanation=f"Compared only against the reference range printed on your report: {ref_range}.",
        doctor_question=question,
    )


def _parse_single_line_to_row(line: str) -> StructuredLabRow | None:
    """Parse a single line into a StructuredLabRow, ignoring metadata lines."""
    raw = line.strip()
    if not raw or is_metadata_line(raw):
        return None

    cols = _split_table_columns(raw)
    cleaned = re.sub(r"\s+", " ", " ".join(cols) if cols else raw).strip()

    # Check inline banded ranges (e.g. "Total Cholesterol 218 mg/dL Desirable <200 | Borderline 200-240 | High >240")
    head_before_bands, inline_bands = _extract_inline_bands(cleaned)
    if inline_bands:
        hm = _HEAD_RE.match(head_before_bands.strip())
        if hm:
            name = hm.group("name").strip(" :-|\t")
            if name and re.search(r"[A-Za-z]", name) and not is_metadata_line(name):
                return StructuredLabRow(
                    name=name,
                    value=hm.group("value"),
                    unit=(hm.group("unit") or "").strip(" :-|\t"),
                    range_bands=inline_bands,
                )

    # Check age/sex conditional ranges on a single line
    if _CONDITIONAL_RANGE_RE.search(cleaned):
        m = re.match(
            rf"^(?P<name>[A-Za-z][A-Za-z0-9 ()/.,-]*?)\s+(?P<value>{_NUMBER_RE})"
            rf"(?:\s*(?:{_FLAG_TOKEN_RE}))?"
            rf"(?:\s*(?P<unit>[/%A-Za-zµμ][A-Za-z0-9µμ/^.%-]*))?"
            rf"\s+(?P<rest>.+)$",
            cleaned,
            re.IGNORECASE,
        )
        if m and _CONDITIONAL_RANGE_RE.search(m.group("rest")):
            name = m.group("name").strip(" :-|\t")
            if name and not is_metadata_line(name):
                return StructuredLabRow(
                    name=name,
                    value=m.group("value"),
                    unit=(m.group("unit") or "").strip(),
                    reference_range=m.group("rest").strip(),
                )

    # Standard numeric line with trailing range
    range_match = _RANGE_END_RE.search(cleaned)
    if range_match:
        head = cleaned[: range_match.start()].strip()
        head_match = _HEAD_RE.match(head)
        if head_match:
            name = head_match.group("name").strip(" :-|\t")
            if name and re.search(r"[A-Za-z]", name) and not is_metadata_line(name):
                value_text = head_match.group("value")
                value_unit = (head_match.group("unit") or "").strip(" :-|\t")
                range_unit = (range_match.group("range_unit") or "").strip(" :-|\t")
                if range_unit and _CONDITIONAL_RANGE_RE.search(range_unit):
                    return StructuredLabRow(
                        name=name,
                        value=value_text,
                        unit=value_unit,
                        reference_range=cleaned[range_match.start() :].strip(),
                    )
                raw_range = range_match.group("range").strip()
                # If both units are present and differ, preserve range_unit inside reference_range
                if value_unit and range_unit and _normalize_unit(value_unit) != _normalize_unit(range_unit):
                    ref_text = f"{raw_range} {range_unit}".strip()
                elif range_unit and not value_unit:
                    ref_text = f"{raw_range} {range_unit}".strip()
                else:
                    ref_text = raw_range
                return StructuredLabRow(
                    name=name,
                    value=value_text,
                    unit=value_unit or range_unit,
                    reference_range=ref_text,
                )

    # Word results (Positive, Negative, Non-reactive, etc.)
    word_match = _WORD_RESULT_RE.match(cleaned)
    if word_match:
        name = word_match.group("name").strip(" :-|\t")
        if name and re.search(r"[A-Za-z]", name) and not is_metadata_line(name):
            return StructuredLabRow(
                name=name,
                value=word_match.group("value").strip(),
                unit="",
                reference_range=(word_match.group("rest") or "").strip(" :-|\t"),
            )

    return None


def parse_lab_line(line: str) -> LabResult | None:
    """Parse and evaluate a single lab report line. Return None if unreadable or metadata."""
    row = _parse_single_line_to_row(line)
    if row is None:
        return None
    result = evaluate_structured_row(row)
    # Preserve backwards-compatible behavior: reversed ranges like "100 - 30" return None
    if result.status_reason == "Reference range bounds are invalid or reversed.":
        return None
    return result


def parse_lab_text_to_rows(text: str) -> tuple[list[StructuredLabRow], list[str]]:
    """Parse multiline lab report text (typed or pypdf) into StructuredLabRow objects.

    Joins multi-line test blocks like:
        SERUM UREA
        Method : Urease/Cobas Pure
        28 mg/dL
        15 - 45 mg/dL
    and multi-line banded ranges like:
        TOTAL CHOLESTEROL 218 mg/dL
        Desirable <200
        Borderline 200-240
        High >240
    """
    raw_lines = [line.strip() for line in text.splitlines() if line.strip()]
    rows: list[StructuredLabRow] = []
    unreadable: list[str] = []

    i = 0
    while i < len(raw_lines):
        line = raw_lines[i]

        # Skip metadata lines completely (never treat Method: lines as tests!)
        if is_metadata_line(line):
            i += 1
            continue

        # 1. Try single-line parse, then absorb following band lines if any
        single = _parse_single_line_to_row(line)
        if single is not None:
            collected_bands: list[RangeBand] = list(single.range_bands)
            j = i + 1
            while j < len(raw_lines):
                nxt = raw_lines[j]
                if is_metadata_line(nxt):
                    j += 1
                    continue
                band = _parse_band_item(nxt)
                if band is not None:
                    collected_bands.append(band)
                    j += 1
                else:
                    break
            if collected_bands:
                single = StructuredLabRow(
                    name=single.name,
                    value=single.value,
                    unit=single.unit,
                    reference_range=single.reference_range,
                    range_bands=tuple(collected_bands),
                )
            rows.append(single)
            i = j
            continue

        # 2. Try "<name> <value> [unit]" followed by bands or range/conditional lines
        head_only = _HEAD_RE.match(re.sub(r"\s+", " ", line))
        if head_only:
            name = head_only.group("name").strip(" :-|\t")
            if name and re.search(r"[A-Za-z]", name) and not is_metadata_line(name):
                value_text = head_only.group("value")
                unit_text = (head_only.group("unit") or "").strip(" :-|\t")
                j = i + 1
                bands: list[RangeBand] = []
                ref_lines: list[str] = []
                while j < len(raw_lines) and (j - i) <= 6:
                    nxt = raw_lines[j]
                    if is_metadata_line(nxt):
                        j += 1
                        continue
                    band = _parse_band_item(nxt)
                    if band is not None:
                        bands.append(band)
                        j += 1
                        continue
                    if _parse_single_line_to_row(nxt) is not None:
                        break
                    pure_range = _PURE_RANGE_RE.match(nxt)
                    if pure_range and not bands and not ref_lines:
                        ref_lines.append(nxt)
                        j += 1
                        continue
                    if _CONTINUATION_RE.match(nxt) or _CONDITIONAL_RANGE_RE.search(nxt):
                        ref_lines.append(nxt)
                        j += 1
                        continue
                    break

                if bands:
                    rows.append(
                        StructuredLabRow(
                            name=name,
                            value=value_text,
                            unit=unit_text,
                            range_bands=tuple(bands),
                        )
                    )
                    i = j
                    continue
                if ref_lines:
                    rows.append(
                        StructuredLabRow(
                            name=name,
                            value=value_text,
                            unit=unit_text,
                            reference_range=" / ".join(ref_lines),
                        )
                    )
                    i = j
                    continue

        # 3. Try multi-line block starting with a test-name-only line (no digits):
        #    SERUM UREA
        #    Method : Urease/Cobas Pure
        #    28 mg/dL
        #    15 - 45 mg/dL
        if re.search(r"[A-Za-z]", line) and not re.search(r"\d", line) and _parse_band_item(line) is None:
            test_name = line.strip(" :-|\t")
            j = i + 1
            found_value = ""
            found_unit = ""
            found_range = ""
            found_bands: list[RangeBand] = []
            while j < len(raw_lines) and (j - i) <= 6:
                nxt = raw_lines[j]
                if is_metadata_line(nxt):
                    j += 1
                    continue
                if not found_value:
                    vm = _PURE_VALUE_RE.match(nxt)
                    if vm:
                        found_value = vm.group("value")
                        found_unit = (vm.group("unit") or "").strip()
                        j += 1
                        continue
                    break
                band = _parse_band_item(nxt)
                if band is not None:
                    found_bands.append(band)
                    j += 1
                    continue
                if not found_range and not found_bands:
                    pm = _PURE_RANGE_RE.match(nxt)
                    if pm:
                        found_range = nxt
                        j += 1
                        continue
                break

            if found_value:
                rows.append(
                    StructuredLabRow(
                        name=test_name,
                        value=found_value,
                        unit=found_unit,
                        reference_range=found_range,
                        range_bands=tuple(found_bands),
                    )
                )
                i = j
                continue

        # Otherwise keep visible as unreadable
        unreadable.append(line)
        i += 1

    return rows, unreadable


def parse_lab_report(text: str) -> LabReport:
    """Parse a multiline lab report into evaluated results and unreadable lines."""
    rows, unreadable = parse_lab_text_to_rows(text)
    results: list[LabResult] = []
    for row in rows:
        res = evaluate_structured_row(row)
        if res.status_reason == "Reference range bounds are invalid or reversed.":
            unreadable.append(res.raw)
        else:
            results.append(res)
    return LabReport(results=results, unreadable=unreadable, rows=rows)


def evaluate_rows(rows: list[StructuredLabRow]) -> LabReport:
    """Evaluate a list of user-checked StructuredLabRow objects in Python."""
    results = [evaluate_structured_row(row) for row in rows if row.name.strip() or row.value.strip()]
    return LabReport(results=results, unreadable=[], rows=rows)
