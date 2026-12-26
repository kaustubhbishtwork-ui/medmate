"""Medicine parser, schedule builder, and RFC 5545 (.ics) exporter.

Safety rules:
- Never guesses times for SOS, "as needed", PRN, weekly, monthly, or unclear entries.
- Only verified entries with explicit time slots appear in schedules or .ics exports.
- Any edit to an entry clears its verification flag.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
import re
from typing import Literal

TimeSlot = Literal["Morning", "Afternoon", "Evening", "Bedtime"]

ALL_TIME_SLOTS: tuple[TimeSlot, ...] = ("Morning", "Afternoon", "Evening", "Bedtime")

DEFAULT_SLOT_TIMES: dict[TimeSlot, time] = {
    "Morning": time(8, 0),
    "Afternoon": time(13, 0),
    "Evening": time(18, 0),
    "Bedtime": time(21, 0),
}

SAMPLE_MEDICINES = """Tab Metformin 500 mg 1-0-1 after food x 30 days
Tab Atorvastatin 10 mg HS x 30 days
Cap Pantoprazole 40 mg OD before food x 14 days
Tab Paracetamol 500 mg SOS for fever
Tab Vitamin D3 60000 IU weekly x 8 weeks
Tab Calcium 500 mg every other day
"""

# Words indicating dosage form at the start of a line
_FORM_RE = re.compile(
    r"^(?:tab(?:let)?|cap(?:sule)?|syr(?:up)?|inj(?:ection)?|drop(?:s)?|oint(?:ment)?|cream|gel|inhaler|susp(?:ension)?)\.?\s+",
    re.IGNORECASE,
)

# Dose pattern like "500 mg", "10 mg", "60000 IU", "5 mL", "0.5 mg"
_DOSE_RE = re.compile(
    r"\b(?P<dose>\d{1,3}(?:,\d{3})*(?:\.\d+)?|\d+(?:\.\d+)?)\s*(?P<unit>mg|mcg|g|ml|iu|units?)\b",
    re.IGNORECASE,
)

# Unschedulable / ambiguous frequency rules checked FIRST so we never guess times
_NEVER_GUESS_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"\b(?:sos|s\.o\.s\.?|prn|p\.r\.n\.?|as\s+needed|when\s+needed|if\s+needed)\b", re.IGNORECASE),
        "As-needed (SOS/PRN) medicine — take only as advised on the prescription. Times are not guessed.",
    ),
    (
        re.compile(r"\b(?:once\s+a\s+week|once\s+weekly|weekly|every\s+week)\b", re.IGNORECASE),
        "Weekly medicine — check which day of the week to take it. Times are not guessed.",
    ),
    (
        re.compile(r"\b(?:once\s+a\s+month|once\s+monthly|monthly|every\s+month)\b", re.IGNORECASE),
        "Monthly medicine — check which date to take it. Times are not guessed.",
    ),
    (
        re.compile(r"\b(?:alternate\s+days?|every\s+other\s+day|qod)\b", re.IGNORECASE),
        "Alternate-day schedule — verify the exact start date. Times are not guessed.",
    ),
]

# Explicit slot pattern: 1-0-1, 1-1-1, 1/2-0-1/2, 1-0-0-1
_SLOT_PATTERN_RE = re.compile(
    r"\b(?P<p1>\d+/\d+|\d+(?:\.\d+)?)\s*-\s*"
    r"(?P<p2>\d+/\d+|\d+(?:\.\d+)?)\s*-\s*"
    r"(?P<p3>\d+/\d+|\d+(?:\.\d+)?)"
    r"(?:\s*-\s*(?P<p4>\d+/\d+|\d+(?:\.\d+)?))?\b"
)

# Standard Latin/shorthand frequency codes
_FREQ_CODES: list[tuple[re.Pattern[str], str, list[TimeSlot]]] = [
    (re.compile(r"\b(?:tds|tid|t\.d\.s\.?|t\.i\.d\.?|thrice\s+daily|three\s+times\s+(?:a\s+)?day)\b", re.IGNORECASE), "TDS", ["Morning", "Afternoon", "Evening"]),
    (re.compile(r"\b(?:bd|bid|b\.d\.?|b\.i\.d\.?|twice\s+daily|two\s+times\s+(?:a\s+)?day)\b", re.IGNORECASE), "BD", ["Morning", "Evening"]),
    (re.compile(r"\b(?:od|o\.d\.?|once\s+daily|daily|once\s+a\s+day)\b", re.IGNORECASE), "OD", ["Morning"]),
    (re.compile(r"\b(?:hs|h\.s\.?|at\s+bedtime|bedtime|at\s+night)\b", re.IGNORECASE), "HS", ["Bedtime"]),
]

# Food timing
_FOOD_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\b(?:empty\s+stomach)\b", re.IGNORECASE), "Empty stomach"),
    (re.compile(r"\b(?:before\s+(?:food|meals?)|a\.?c\.?)\b", re.IGNORECASE), "Before food"),
    (re.compile(r"\b(?:after\s+(?:food|meals?)|p\.?c\.?)\b", re.IGNORECASE), "After food"),
    (re.compile(r"\b(?:with\s+(?:food|meals?))\b", re.IGNORECASE), "With food"),
]

# Duration patterns: "x 30 days", "for 5 days", "7 days", "2 weeks"
_DURATION_RE = re.compile(
    r"(?:\b(?:for|x|×)\s*)?(?P<num>\d+)\s*(?P<unit>days?|d|weeks?|wks?)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MedicineEntry:
    """A single parsed medicine entry."""

    entry_id: str
    raw: str
    name: str
    dose: str
    frequency_label: str
    time_slots: tuple[TimeSlot, ...]
    slot_doses: dict[TimeSlot, str]
    food_timing: str
    duration_days: int | None
    needs_review: bool
    review_reason: str | None
    verified: bool = False


@dataclass(frozen=True)
class ScheduleItem:
    """A verified medicine reminder placed in a specific time-of-day bucket."""

    entry_id: str
    time_slot: TimeSlot
    clock_time: time
    name: str
    dose: str
    slot_dose: str
    food_timing: str
    duration_days: int | None


def _is_nonzero(token: str) -> bool:
    if "/" in token:
        num, den = token.split("/", 1)
        try:
            return float(num) / float(den) > 0
        except (ValueError, ZeroDivisionError):
            return False
    try:
        return float(token) > 0
    except ValueError:
        return False


def _extract_duration_days(text: str) -> tuple[int | None, str]:
    match = _DURATION_RE.search(text)
    if not match:
        return None, text
    num = int(match.group("num"))
    unit = match.group("unit").lower()
    if num <= 0:
        return None, text
    days = num * 7 if unit.startswith("w") else num
    cleaned = (text[: match.start()] + " " + text[match.end() :]).strip()
    return days, re.sub(r"\s+", " ", cleaned)


def _extract_food_timing(text: str) -> tuple[str, str]:
    for pattern, label in _FOOD_PATTERNS:
        match = pattern.search(text)
        if match:
            cleaned = (text[: match.start()] + " " + text[match.end() :]).strip()
            return label, re.sub(r"\s+", " ", cleaned)
    return "Not specified", text


def _extract_name(text: str) -> str:
    cleaned = _FORM_RE.sub("", text.strip())
    # Strip trailing punctuation/connectors left behind after removing tokens
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,;-x×")
    cleaned = re.sub(r"\b(?:for|with|take)\b\s*$", "", cleaned, flags=re.IGNORECASE).strip(" ,;-")
    return cleaned or text.strip()


def parse_medicine_line(line: str, entry_id: str = "med-1") -> MedicineEntry | None:
    """Parse one medicine line. Never guesses times for SOS, weekly, monthly, or unclear entries."""
    raw = line.strip()
    if not raw:
        return None

    working = re.sub(r"\s+", " ", raw)

    # 1. Extract dose
    dose = ""
    dose_match = _DOSE_RE.search(working)
    if dose_match:
        dose = f"{dose_match.group('dose')} {dose_match.group('unit')}"
        working = re.sub(r"\s+", " ", (working[: dose_match.start()] + " " + working[dose_match.end() :]).strip())

    # 2. Extract duration
    duration_days, working = _extract_duration_days(working)

    # 3. Extract food timing
    food_timing, working = _extract_food_timing(working)

    # 4. Check non-schedulable / never-guess patterns BEFORE looking for frequency codes
    for pattern, reason in _NEVER_GUESS_PATTERNS:
        match = pattern.search(working)
        if match:
            freq_label = match.group(0).strip()
            name_part = re.sub(r"\s+", " ", (working[: match.start()] + " " + working[match.end() :]).strip())
            return MedicineEntry(
                entry_id=entry_id,
                raw=raw,
                name=_extract_name(name_part),
                dose=dose,
                frequency_label=freq_label,
                time_slots=(),
                slot_doses={},
                food_timing=food_timing,
                duration_days=duration_days,
                needs_review=True,
                review_reason=reason,
                verified=False,
            )

    # 5. Check explicit slot pattern like 1-0-1 or 1-1-1-1
    slot_match = _SLOT_PATTERN_RE.search(working)
    if slot_match:
        freq_label = re.sub(r"\s+", "", slot_match.group(0))
        tokens = [slot_match.group("p1"), slot_match.group("p2"), slot_match.group("p3")]
        slot_names: list[TimeSlot]
        if slot_match.group("p4") is not None:
            tokens.append(slot_match.group("p4"))
            slot_names = ["Morning", "Afternoon", "Evening", "Bedtime"]
        else:
            slot_names = ["Morning", "Afternoon", "Evening"]

        chosen_slots: list[TimeSlot] = []
        slot_doses: dict[TimeSlot, str] = {}
        for slot_name, tok in zip(slot_names, tokens):
            if _is_nonzero(tok):
                chosen_slots.append(slot_name)
                slot_doses[slot_name] = tok

        name_part = re.sub(r"\s+", " ", (working[: slot_match.start()] + " " + working[slot_match.end() :]).strip())
        if not chosen_slots:
            return MedicineEntry(
                entry_id=entry_id,
                raw=raw,
                name=_extract_name(name_part),
                dose=dose,
                frequency_label=freq_label,
                time_slots=(),
                slot_doses={},
                food_timing=food_timing,
                duration_days=duration_days,
                needs_review=True,
                review_reason="Pattern has zero doses — check the prescription before scheduling.",
                verified=False,
            )

        return MedicineEntry(
            entry_id=entry_id,
            raw=raw,
            name=_extract_name(name_part),
            dose=dose,
            frequency_label=freq_label,
            time_slots=tuple(chosen_slots),
            slot_doses=slot_doses,
            food_timing=food_timing,
            duration_days=duration_days,
            needs_review=False,
            review_reason=None,
            verified=False,
        )

    # 6. Check shorthand frequency codes (OD, BD, TDS, HS)
    for pattern, label, slots in _FREQ_CODES:
        match = pattern.search(working)
        if match:
            name_part = re.sub(r"\s+", " ", (working[: match.start()] + " " + working[match.end() :]).strip())
            return MedicineEntry(
                entry_id=entry_id,
                raw=raw,
                name=_extract_name(name_part),
                dose=dose,
                frequency_label=label,
                time_slots=tuple(slots),
                slot_doses={s: "1" for s in slots},
                food_timing=food_timing,
                duration_days=duration_days,
                needs_review=False,
                review_reason=None,
                verified=False,
            )

    # 7. Unclear / unrecognized frequency -> NEVER guess times
    return MedicineEntry(
        entry_id=entry_id,
        raw=raw,
        name=_extract_name(working),
        dose=dose,
        frequency_label="Unclear",
        time_slots=(),
        slot_doses={},
        food_timing=food_timing,
        duration_days=duration_days,
        needs_review=True,
        review_reason="Frequency was not clearly recognized. Please confirm with your prescription — times are not guessed.",
        verified=False,
    )


def parse_medicines(text: str) -> list[MedicineEntry]:
    """Parse a multiline medicine list."""
    entries: list[MedicineEntry] = []
    index = 1
    for line in text.splitlines():
        if not line.strip():
            continue
        parsed = parse_medicine_line(line, entry_id=f"med-{index}")
        if parsed is not None:
            entries.append(parsed)
            index += 1
    return entries


def edit_medicine_entry(
    entry: MedicineEntry,
    *,
    name: str | None = None,
    dose: str | None = None,
    food_timing: str | None = None,
    duration_days: int | None = ...,  # type: ignore[assignment]
    time_slots: tuple[TimeSlot, ...] | None = None,
) -> MedicineEntry:
    """Return an updated copy of an entry and ALWAYS clear verified=False."""
    new_name = entry.name if name is None else name.strip()
    new_dose = entry.dose if dose is None else dose.strip()
    new_food = entry.food_timing if food_timing is None else food_timing.strip() or "Not specified"
    new_duration = entry.duration_days if duration_days is ... else duration_days
    new_slots = entry.time_slots if time_slots is None else tuple(s for s in ALL_TIME_SLOTS if s in time_slots)

    new_slot_doses = {
        s: entry.slot_doses.get(s, "1") for s in new_slots
    }

    return replace(
        entry,
        name=new_name,
        dose=new_dose,
        food_timing=new_food,
        duration_days=new_duration,
        time_slots=new_slots,
        slot_doses=new_slot_doses,
        verified=False,
    )


def build_schedule(entries: list[MedicineEntry]) -> dict[TimeSlot, list[ScheduleItem]]:
    """Group ONLY verified entries with explicit time slots by time of day."""
    schedule: dict[TimeSlot, list[ScheduleItem]] = {slot: [] for slot in ALL_TIME_SLOTS}
    for entry in entries:
        if not entry.verified or not entry.time_slots:
            continue
        for slot in entry.time_slots:
            schedule[slot].append(
                ScheduleItem(
                    entry_id=entry.entry_id,
                    time_slot=slot,
                    clock_time=DEFAULT_SLOT_TIMES[slot],
                    name=entry.name,
                    dose=entry.dose,
                    slot_dose=entry.slot_doses.get(slot, "1"),
                    food_timing=entry.food_timing,
                    duration_days=entry.duration_days,
                )
            )
    return schedule


def _ics_escape(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace(";", r"\;")
        .replace(",", r"\,")
        .replace("\r\n", r"\n")
        .replace("\n", r"\n")
    )


def generate_ics(
    entries: list[MedicineEntry],
    start_date: date | None = None,
) -> str:
    """Generate an RFC 5545 .ics calendar file for verified scheduled medicines."""
    base_date = start_date or date.today()
    now_stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//MedMate//Medicine Reminders//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:MedMate Reminders",
    ]

    schedule = build_schedule(entries)
    for slot in ALL_TIME_SLOTS:
        for item in schedule[slot]:
            dt_start = datetime.combine(base_date, item.clock_time)
            dt_end = dt_start + timedelta(minutes=15)
            summary_parts = [item.name]
            if item.dose:
                summary_parts.append(item.dose)
            summary = " ".join(summary_parts)

            desc_parts = [f"Time of day: {item.time_slot}"]
            if item.slot_dose and item.slot_dose != "1":
                desc_parts.append(f"Quantity: {item.slot_dose}")
            if item.food_timing and item.food_timing != "Not specified":
                desc_parts.append(f"Food timing: {item.food_timing}")
            desc_parts.append("Not medical advice. Always follow your prescription.")
            description = "\n".join(desc_parts)

            uid = f"{item.entry_id}-{slot.lower()}-{base_date.strftime('%Y%m%d')}@medmate.local"

            lines.extend(
                [
                    "BEGIN:VEVENT",
                    f"UID:{uid}",
                    f"DTSTAMP:{now_stamp}",
                    f"DTSTART:{dt_start.strftime('%Y%m%dT%H%M%S')}",
                    f"DTEND:{dt_end.strftime('%Y%m%dT%H%M%S')}",
                    f"SUMMARY:{_ics_escape(summary)}",
                    f"DESCRIPTION:{_ics_escape(description)}",
                ]
            )
            if item.duration_days and item.duration_days > 0:
                lines.append(f"RRULE:FREQ=DAILY;COUNT={item.duration_days}")
            lines.append("END:VEVENT")

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"
