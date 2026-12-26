"""Tests for meds.py."""

from dataclasses import replace
from datetime import date

from meds import (
    SAMPLE_MEDICINES,
    build_schedule,
    edit_medicine_entry,
    generate_ics,
    parse_medicine_line,
    parse_medicines,
)


def test_parse_slot_pattern_1_0_1():
    entry = parse_medicine_line("Tab Metformin 500 mg 1-0-1 after food x 30 days")
    assert entry is not None
    assert entry.name == "Metformin"
    assert entry.dose == "500 mg"
    assert entry.frequency_label == "1-0-1"
    assert entry.time_slots == ("Morning", "Evening")
    assert entry.food_timing == "After food"
    assert entry.duration_days == 30
    assert entry.needs_review is False
    assert entry.verified is False


def test_parse_shorthand_od_bd_tds_hs():
    od = parse_medicine_line("Cap Pantoprazole 40 mg OD before food x 14 days")
    assert od is not None
    assert od.frequency_label == "OD"
    assert od.time_slots == ("Morning",)
    assert od.food_timing == "Before food"
    assert od.duration_days == 14

    bd = parse_medicine_line("Tab Amoxicillin 500 mg BD x 5 days")
    assert bd is not None
    assert bd.frequency_label == "BD"
    assert bd.time_slots == ("Morning", "Evening")
    assert bd.duration_days == 5

    tds = parse_medicine_line("Syr Cough 5 mL TDS for 3 days")
    assert tds is not None
    assert tds.frequency_label == "TDS"
    assert tds.time_slots == ("Morning", "Afternoon", "Evening")
    assert tds.duration_days == 3

    hs = parse_medicine_line("Tab Atorvastatin 10 mg HS x 30 days")
    assert hs is not None
    assert hs.frequency_label == "HS"
    assert hs.time_slots == ("Bedtime",)
    assert hs.duration_days == 30


def test_parse_fractional_slot_pattern():
    entry = parse_medicine_line("Tab Warfarin 2 mg 1/2-0-1/2 with food")
    assert entry is not None
    assert entry.time_slots == ("Morning", "Evening")
    assert entry.slot_doses == {"Morning": "1/2", "Evening": "1/2"}
    assert entry.food_timing == "With food"


def test_never_guess_sos_or_as_needed():
    sos = parse_medicine_line("Tab Paracetamol 500 mg SOS for fever")
    assert sos is not None
    assert sos.needs_review is True
    assert sos.time_slots == ()
    assert sos.review_reason is not None

    as_needed = parse_medicine_line("Inhaler Salbutamol as needed")
    assert as_needed is not None
    assert as_needed.needs_review is True
    assert as_needed.time_slots == ()


def test_never_guess_weekly_or_monthly():
    weekly = parse_medicine_line("Tab Vitamin D3 60000 IU weekly x 8 weeks")
    assert weekly is not None
    assert weekly.needs_review is True
    assert weekly.time_slots == ()
    assert weekly.duration_days == 56

    monthly = parse_medicine_line("Tab Ibandronate 150 mg monthly")
    assert monthly is not None
    assert monthly.needs_review is True
    assert monthly.time_slots == ()


def test_never_guess_unclear_entry():
    unclear = parse_medicine_line("Mystery pill take carefully")
    assert unclear is not None
    assert unclear.needs_review is True
    assert unclear.frequency_label == "Unclear"
    assert unclear.time_slots == ()


def test_unverified_entries_do_not_appear_in_schedule():
    entries = parse_medicines(SAMPLE_MEDICINES)
    schedule = build_schedule(entries)
    assert all(len(items) == 0 for items in schedule.values())


def test_edit_clears_verified_flag():
    entry = parse_medicine_line("Tab Metformin 500 mg 1-0-1 after food x 30 days")
    assert entry is not None
    verified = replace(entry, verified=True)
    edited = edit_medicine_entry(verified, dose="850 mg")
    assert edited.dose == "850 mg"
    assert edited.verified is False


def test_schedule_and_ics_include_only_verified_with_times():
    entries = parse_medicines(SAMPLE_MEDICINES)
    # Mark Metformin (idx 0) and SOS Paracetamol (idx 3) as verified
    verified_entries = []
    for idx, entry in enumerate(entries):
        if idx in (0, 3):
            verified_entries.append(replace(entry, verified=True))
        else:
            verified_entries.append(entry)

    schedule = build_schedule(verified_entries)
    assert len(schedule["Morning"]) == 1
    assert schedule["Morning"][0].name == "Metformin"
    assert len(schedule["Evening"]) == 1
    assert schedule["Afternoon"] == []
    assert schedule["Bedtime"] == []

    ics = generate_ics(verified_entries, start_date=date(2026, 12, 26))
    assert "BEGIN:VCALENDAR" in ics
    assert "END:VCALENDAR" in ics
    assert ics.count("BEGIN:VEVENT") == 2
    assert "SUMMARY:Metformin 500 mg" in ics
    assert "RRULE:FREQ=DAILY;COUNT=30" in ics
    assert "Paracetamol" not in ics
    assert "DTSTART:20261226T080000" in ics
    assert "DTSTART:20261226T180000" in ics
