"""Lab report parser and plain-language explainer.

Uses only the reference range provided on each report line.
Does not diagnose, interpret trends, prescribe treatment, or convert units silently.
"""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Literal

Status = Literal["Low", "High", "In range", "Word result", "Check range", "Check units"]

SAMPLE_LAB_REPORT = """Hemoglobin 10.2 g/dL 12.0 - 15.5
Fasting Glucose 112 mg/dL 70 - 99
Total Cholesterol 185 mg/dL < 200
HDL Cholesterol 36 mg/dL > 40
WBC 12,400 /uL 4,000 - 11,000
TSH 2.1 mIU/L 0.4 - 4.0
Vitamin D 18 ng/mL 30 - 100
Patient Name: Jane Doe
"""

# Supports both western commas (12,400 / 1,250,000) and Indian commas (1,25,000 / 12,34,567)
_NUMBER_RE = r"\d+(?:,\d+)*(?:\.\d+)?"

# Flag markers printed next to values or at line ends (H, L, *, High, Low)
_FLAG_TOKEN_RE = r"(?:\*+|\b(?:H|L)\b)"

# Unit token allowed after a value or after a range (e.g. "mill/cumm", "/cumm", "gm/dl", "%", "mIU/L", "lakhs/cumm")
_UNIT_RE = r"[A-Za-zµμ%][A-Za-z0-9µμ/^.%-]*(?:\s+[A-Za-zµμ%][A-Za-z0-9µμ/^.%-]*)?"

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

# Matches a reference range at the end of a line, optionally followed by a unit (with or without space) and flag.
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

# Matches "<name> <value> [flag] [unit]" before the reference range.
_HEAD_RE = re.compile(
    rf"^(?P<name>.*?)\s+(?P<value>{_NUMBER_RE})"
    rf"(?:\s*(?P<flag>{_FLAG_TOKEN_RE}))?"
    rf"(?:\s*(?P<unit>[/%A-Za-zµμ][A-Za-z0-9µμ/^.%-]*))?"
    rf"(?:\s*(?:{_FLAG_TOKEN_RE}))?\s*$",
    re.IGNORECASE,
)

# Continuation line that looks like part of a multi-line reference range (e.g. "Female: 12.0 - 15.5", "Adult: 0.4 - 4.0")
_CONTINUATION_RE = re.compile(
    rf"^(?:male|female|men|women|adult|child|m|f|age\b|ref(?:erence)?\s*range|normal|below|above|upto|up\s*to|[<>≤≥\d])",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class LabResult:
    """A single parsed lab test result."""

    raw: str
    name: str
    value: float | None
    value_text: str
    unit: str
    range_text: str
    status: Status
    explanation: str
    doctor_question: str | None


@dataclass(frozen=True)
class LabReport:
    """Parsed lab report containing matched results and unreadable lines."""

    results: list[LabResult]
    unreadable: list[str]


_TEST_INFO: dict[str, tuple[str, str]] = {
    "hemoglobin": (
        "Protein in red blood cells that carries oxygen around the body.",
        "Could you explain what my hemoglobin result means for me and whether any follow-up is needed?",
    ),
    "haemoglobin": (
        "Protein in red blood cells that carries oxygen around the body.",
        "Could you explain what my haemoglobin result means for me and whether any follow-up is needed?",
    ),
    "hb": (
        "Short for hemoglobin, the protein in red blood cells that carries oxygen.",
        "Could you explain what my Hb result means and whether anything else should be checked?",
    ),
    "rbc": (
        "Red blood cell count, which measures cells that carry oxygen.",
        "What could explain my red blood cell count being outside the listed range?",
    ),
    "total rbc count": (
        "Red blood cell count, which measures cells that carry oxygen.",
        "What could explain my red blood cell count being outside the listed range?",
    ),
    "pcv": (
        "Packed cell volume (hematocrit), the share of blood made up of red blood cells.",
        "Could you explain my PCV result alongside my haemoglobin and RBC count?",
    ),
    "mcv": (
        "Mean corpuscular volume, the average size of red blood cells.",
        "What might my MCV result indicate when viewed with my other blood counts?",
    ),
    "mch": (
        "Mean corpuscular hemoglobin, the average amount of hemoglobin per red blood cell.",
        "How does my MCH fit with my overall complete blood count?",
    ),
    "mchc": (
        "Mean corpuscular hemoglobin concentration, the concentration of hemoglobin in red blood cells.",
        "How does my MCHC fit with my overall complete blood count?",
    ),
    "rdw": (
        "Red cell distribution width, which measures variation in red blood cell sizes.",
        "What could cause my RDW to be outside the listed range?",
    ),
    "wbc": (
        "White blood cell count, part of the body's immune response.",
        "What could explain my WBC count being outside the listed range?",
    ),
    "total wbc count": (
        "White blood cell count, part of the body's immune response.",
        "What could explain my WBC count being outside the listed range?",
    ),
    "neutrophils": (
        "A type of white blood cell that helps respond to infections and inflammation.",
        "Could you explain what my neutrophils level means in the context of my WBC count?",
    ),
    "lymphocytes": (
        "A type of white blood cell involved in the body's immune defense.",
        "What might explain my lymphocytes level being outside the listed range?",
    ),
    "eosinophils": (
        "A type of white blood cell often associated with allergies or certain immune responses.",
        "Could allergies or another factor explain my eosinophils result?",
    ),
    "monocytes": (
        "A type of white blood cell that helps clean up debris and fight germs.",
        "What might explain my monocytes result in context with my other counts?",
    ),
    "basophils": (
        "A small group of white blood cells involved in allergic and inflammatory responses.",
        "Should my basophils result be reviewed along with my full blood count?",
    ),
    "platelets": (
        "Tiny blood cells that help the blood clot when you have a cut or bruise.",
        "Should we recheck my platelet count or look into why it is outside the range?",
    ),
    "platelet count": (
        "Tiny blood cells that help the blood clot when you have a cut or bruise.",
        "Should we recheck my platelet count or look into why it is outside the range?",
    ),
    "fasting glucose": (
        "Blood sugar level measured after not eating for several hours.",
        "What should my target fasting glucose be, and do I need repeat testing?",
    ),
    "glucose": (
        "Blood sugar level, which gives the body energy.",
        "Does this glucose reading need a follow-up test such as fasting glucose or HbA1c?",
    ),
    "hba1c": (
        "Reflects average blood sugar over roughly the past two to three months.",
        "How does this HbA1c result fit with my overall health goals?",
    ),
    "total cholesterol": (
        "Combined amount of cholesterol measured in the blood.",
        "How should I interpret my total cholesterol alongside HDL, LDL, and triglycerides?",
    ),
    "ldl": (
        "Often called 'bad' cholesterol; high levels can build up in blood vessels over time.",
        "Should I make any changes or repeat my LDL test based on this number?",
    ),
    "ldl cholesterol": (
        "Often called 'bad' cholesterol; high levels can build up in blood vessels over time.",
        "Should I make any changes or repeat my LDL test based on this number?",
    ),
    "hdl": (
        "Often called 'good' cholesterol; it helps carry excess cholesterol away.",
        "What can I ask or consider regarding my HDL level being outside the listed range?",
    ),
    "hdl cholesterol": (
        "Often called 'good' cholesterol; it helps carry excess cholesterol away.",
        "What can I ask or consider regarding my HDL level being outside the listed range?",
    ),
    "triglycerides": (
        "A type of fat in the blood that the body uses for energy.",
        "Could diet, fasting status, or other factors affect my triglycerides result?",
    ),
    "tsh": (
        "Thyroid-stimulating hormone, which helps regulate how fast the thyroid works.",
        "Does this TSH level suggest checking other thyroid numbers or repeating the test?",
    ),
    "vitamin d": (
        "A nutrient that helps support bone health and several body functions.",
        "Should I discuss sunlight, diet, or vitamin D supplementation with you?",
    ),
    "vitamin b12": (
        "A vitamin important for nerve function and making red blood cells.",
        "Could this vitamin B12 level need follow-up testing or dietary adjustments?",
    ),
    "creatinine": (
        "A waste product filtered by the kidneys, often checked to monitor kidney function.",
        "How does this creatinine number relate to my overall kidney health?",
    ),
    "ferritin": (
        "Reflects how much iron the body has stored.",
        "Should we look at my iron levels together with my red blood cell counts?",
    ),
}

_GENERIC_EXPLANATION = (
    "A lab measurement compared only against the reference range shown on your report."
)


def _to_float(num_text: str) -> float:
    return float(num_text.replace(",", ""))


def _normalize_unit(unit: str) -> str:
    """Normalize unit text for equality check only — never converts between units."""
    cleaned = re.sub(r"\s+", "", unit.strip().lower())
    # Standard spelling/casing equivalence only (no unit conversion!)
    cleaned = cleaned.replace("µ", "u").replace("μ", "u")
    cleaned = cleaned.replace("gm/", "g/")
    return cleaned


def _lookup_info(name: str) -> tuple[str, str]:
    normalized = re.sub(r"\s+", " ", name.strip().lower())
    if normalized in _TEST_INFO:
        return _TEST_INFO[normalized]
    for key, info in _TEST_INFO.items():
        if re.search(rf"\b{re.escape(key)}\b", normalized):
            return info
    return (
        _GENERIC_EXPLANATION,
        f"My {name.strip()} result is outside the listed range. What might explain this and do I need a follow-up?",
    )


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


def _clean_flag(text: str) -> str:
    return re.sub(rf"\s*{_FLAG_TOKEN_RE}\s*$", "", text.strip(), flags=re.IGNORECASE).strip()


def _split_table_columns(line: str) -> list[str]:
    """Split table-like rows separated by tabs or 2+ spaces."""
    if "\t" in line:
        return [c.strip() for c in line.split("\t") if c.strip()]
    return [c.strip() for c in re.split(r"\s{2,}", line.strip()) if c.strip()]


def _parse_word_result(cleaned: str, raw: str) -> LabResult | None:
    match = _WORD_RESULT_RE.match(cleaned)
    if not match:
        return None
    name = match.group("name").strip(" :-|\t")
    if not name or not re.search(r"[A-Za-z]", name):
        return None
    word_val = match.group("value").strip()
    rest = (match.group("rest") or "").strip(" :-|\t")
    explanation, _ = _lookup_info(name)
    return LabResult(
        raw=raw,
        name=name,
        value=None,
        value_text=word_val,
        unit="",
        range_text=rest or "Not numeric",
        status="Word result",
        explanation=f"{explanation} Reported as '{word_val}'.",
        doctor_question=f"Could you explain what my {name} result ('{word_val}') means for me?",
    )


def _parse_conditional_range(cleaned: str, raw: str) -> LabResult | None:
    """Detect numeric lines with age/sex-dependent or multi-condition ranges without guessing."""
    if not _CONDITIONAL_RANGE_RE.search(cleaned):
        return None
    # Match "<name> <value> [flag] [unit] <rest containing Male/Female/Adult/etc.>"
    m = re.match(
        rf"^(?P<name>[A-Za-z][A-Za-z0-9 ()/.,-]*?)\s+(?P<value>{_NUMBER_RE})"
        rf"(?:\s*(?:{_FLAG_TOKEN_RE}))?"
        rf"(?:\s*(?P<unit>[/%A-Za-zµμ][A-Za-z0-9µμ/^.%-]*))?"
        rf"\s+(?P<rest>.+)$",
        cleaned,
        re.IGNORECASE,
    )
    if not m:
        return None
    rest = m.group("rest").strip()
    if not _CONDITIONAL_RANGE_RE.search(rest):
        return None
    name = m.group("name").strip(" :-|\t")
    if not name or not re.search(r"[A-Za-z]", name):
        return None
    value_text = m.group("value")
    unit = (m.group("unit") or "").strip()
    explanation, _ = _lookup_info(name)
    return LabResult(
        raw=raw,
        name=name,
        value=_to_float(value_text),
        value_text=value_text,
        unit=unit,
        range_text=rest,
        status="Check range",
        explanation=f"{explanation} This reference range depends on age or sex, so no automatic status was assigned.",
        doctor_question=f"Which reference range applies to my {name} result ({value_text} {unit})?".replace(" )", ")"),
    )


def parse_lab_line(line: str) -> LabResult | None:
    """Parse a single lab report line. Return None if unreadable."""
    raw = line.strip()
    if not raw:
        return None

    # Normalize tabs and repeated spaces (table columns) into single spaces for regex matching
    cols = _split_table_columns(raw)
    cleaned = re.sub(r"\s+", " ", " ".join(cols) if cols else raw).strip()

    # 1. Age/sex-dependent ranges -> ask user to check instead of guessing
    conditional = _parse_conditional_range(cleaned, raw)
    if conditional is not None:
        return conditional

    # 2. Numeric result + range (unit before range, after range, or both; optional H/L/* flags)
    range_match = _RANGE_END_RE.search(cleaned)
    if range_match:
        head = cleaned[: range_match.start()].strip()
        head_match = _HEAD_RE.match(head)
        if head_match:
            name = head_match.group("name").strip(" :-|\t")
            if name and re.search(r"[A-Za-z]", name):
                value_text = head_match.group("value")
                value_unit = (head_match.group("unit") or "").strip(" :-|\t")
                range_unit = (range_match.group("range_unit") or "").strip(" :-|\t")
                # Guard against swallowing trailing words that aren't units (e.g. "Male"/"Female")
                if range_unit and _CONDITIONAL_RANGE_RE.search(range_unit):
                    return _parse_conditional_range(cleaned, raw)

                # Guard against unit mismatch: never convert units silently!
                if value_unit and range_unit and _normalize_unit(value_unit) != _normalize_unit(range_unit):
                    explanation, _ = _lookup_info(name)
                    range_display = f"{range_match.group('range').strip()} {range_unit}".strip()
                    return LabResult(
                        raw=raw,
                        name=name,
                        value=_to_float(value_text),
                        value_text=value_text,
                        unit=value_unit,
                        range_text=range_display,
                        status="Check units",
                        explanation=(
                            f"{explanation} The result unit ('{value_unit}') differs from the range unit "
                            f"('{range_unit}'), so MedMate did not convert or assign a status."
                        ),
                        doctor_question=(
                            f"Could you check my {name} result ({value_text} {value_unit}) against the range "
                            f"({range_display})?"
                        ),
                    )

                display_unit = value_unit or range_unit
                raw_range = range_match.group("range").strip()
                value = _to_float(value_text)

                status = _evaluate_numeric_status(
                    value,
                    raw_range,
                    range_match.group("bound"),
                    range_match.group("low"),
                    range_match.group("high"),
                )
                if status is None:
                    return None

                range_text = f"{raw_range} {range_unit}".strip() if range_unit and not value_unit else raw_range
                explanation, question = _lookup_info(name)
                doctor_question = None if status == "In range" else question

                return LabResult(
                    raw=raw,
                    name=name,
                    value=value,
                    value_text=value_text,
                    unit=display_unit,
                    range_text=range_text,
                    status=status,
                    explanation=explanation,
                    doctor_question=doctor_question,
                )

    # 3. Results expressed in words (e.g. Positive, Negative, Reactive, Non-reactive)
    word_result = _parse_word_result(cleaned, raw)
    if word_result is not None:
        return word_result

    return None


def _try_merge_multiline(lines: list[str], index: int) -> tuple[LabResult | None, int]:
    """Handle tests whose reference range spans the next line (e.g. Male / Female ranges)."""
    current = lines[index].strip()
    if index + 1 >= len(lines):
        return None, 1

    # Match "<name> <value> [unit]" with no range on current line
    head_only = _HEAD_RE.match(re.sub(r"\s+", " ", current))
    if not head_only:
        return None, 1
    name = head_only.group("name").strip(" :-|\t")
    if not name or not re.search(r"[A-Za-z]", name):
        return None, 1

    # Collect 1 or 2 following continuation lines that look like range lines
    collected = [current]
    consumed = 1
    while index + consumed < len(lines) and consumed <= 2:
        nxt = lines[index + consumed].strip()
        if not nxt:
            break
        # Don't swallow another complete lab line
        if parse_lab_line(nxt) is not None:
            break
        if _CONTINUATION_RE.match(nxt) or _CONDITIONAL_RANGE_RE.search(nxt):
            collected.append(nxt)
            consumed += 1
        else:
            break

    if consumed == 1:
        return None, 1

    range_lines = " / ".join(collected[1:])
    combined_raw = " | ".join(collected)
    value_text = head_only.group("value")
    unit = (head_only.group("unit") or "").strip(" :-|\t")
    explanation, _ = _lookup_info(name)

    return (
        LabResult(
            raw=combined_raw,
            name=name,
            value=_to_float(value_text),
            value_text=value_text,
            unit=unit,
            range_text=range_lines,
            status="Check range",
            explanation=(
                f"{explanation} This reference range spans multiple lines, so please check which "
                "line applies to you."
            ),
            doctor_question=f"Which printed range applies to my {name} result ({value_text} {unit})?".replace(" )", ")"),
        ),
        consumed,
    )


def parse_lab_report(text: str) -> LabReport:
    """Parse a multiline lab report without silently dropping unreadable lines."""
    results: list[LabResult] = []
    unreadable: list[str] = []
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    i = 0
    while i < len(lines):
        parsed = parse_lab_line(lines[i])
        if parsed is not None:
            results.append(parsed)
            i += 1
            continue

        merged, consumed = _try_merge_multiline(lines, i)
        if merged is not None:
            results.append(merged)
            i += consumed
            continue

        unreadable.append(lines[i])
        i += 1

    return LabReport(results=results, unreadable=unreadable)
