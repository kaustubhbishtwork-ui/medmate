"""Tests for labs.py."""

from labs import SAMPLE_LAB_REPORT, parse_lab_line, parse_lab_report


def test_parse_closed_range_low():
    result = parse_lab_line("Hemoglobin 10.2 g/dL 12.0 - 15.5")
    assert result is not None
    assert result.name == "Hemoglobin"
    assert result.value == 10.2
    assert result.unit == "g/dL"
    assert result.range_text == "12.0 - 15.5"
    assert result.status == "Low"
    assert result.explanation
    assert result.doctor_question is not None


def test_parse_closed_range_in_range_has_no_doctor_question():
    result = parse_lab_line("TSH 2.1 mIU/L 0.4 - 4.0")
    assert result is not None
    assert result.status == "In range"
    assert result.doctor_question is None


def test_parse_closed_range_high():
    result = parse_lab_line("Fasting Glucose 112 mg/dL 70 - 99")
    assert result is not None
    assert result.status == "High"
    assert result.doctor_question is not None


def test_parse_upper_bound_less_than():
    ok = parse_lab_line("Total Cholesterol 185 mg/dL < 200")
    assert ok is not None
    assert ok.status == "In range"

    borderline = parse_lab_line("Total Cholesterol 200 mg/dL < 200")
    assert borderline is not None
    assert borderline.status == "High"


def test_parse_lower_bound_greater_than():
    low = parse_lab_line("HDL Cholesterol 36 mg/dL > 40")
    assert low is not None
    assert low.status == "Low"

    ok = parse_lab_line("HDL Cholesterol 55 mg/dL > 40")
    assert ok is not None
    assert ok.status == "In range"


def test_parse_numbers_with_commas():
    result = parse_lab_line("WBC 12,400 /uL 4,000 - 11,000")
    assert result is not None
    assert result.value == 12400.0
    assert result.value_text == "12,400"
    assert result.status == "High"

    platelets = parse_lab_line("Platelets 250,000 /uL 150,000 - 450,000")
    assert platelets is not None
    assert platelets.status == "In range"


def test_parse_en_dash_and_to_ranges():
    r1 = parse_lab_line("Potassium 4.2 mmol/L 3.5–5.1")
    assert r1 is not None and r1.status == "In range"

    r2 = parse_lab_line("HbA1c 6.1 % 4.0 to 5.6")
    assert r2 is not None and r2.status == "High"


def test_parse_inclusive_bounds():
    r1 = parse_lab_line("LDL 100 mg/dL <= 100")
    assert r1 is not None and r1.status == "In range"

    r2 = parse_lab_line("eGFR 60 mL/min >= 60")
    assert r2 is not None and r2.status == "In range"


def test_unreadable_lines_are_never_dropped():
    text = """Hemoglobin 10.2 g/dL 12.0 - 15.5
Random header text
123 456 789
Vitamin D 18 ng/mL 100 - 30
"""
    report = parse_lab_report(text)
    assert len(report.results) == 1
    assert report.results[0].name == "Hemoglobin"
    assert report.unreadable == [
        "Random header text",
        "123 456 789",
        "Vitamin D 18 ng/mL 100 - 30",
    ]


def test_sample_lab_report_parses_expected_counts():
    report = parse_lab_report(SAMPLE_LAB_REPORT)
    assert len(report.results) == 7
    assert report.unreadable == []


def test_unknown_test_gets_generic_explanation_and_question():
    result = parse_lab_line("Zirconium 9.9 mg/L 1.0 - 5.0")
    assert result is not None
    assert result.status == "High"
    assert "reference range" in result.explanation.lower()
    assert result.doctor_question is not None


def test_user_14_line_cbc_report():
    text = """Total RBC Count 4.4 mill/cumm 3.8 - 6.0 mill/cumm
Haemoglobin 13.6 gm/dl 11 - 17 gm/dl
PCV 41 % 33 - 54 %
MCV 93 fL 80 - 100 fL
MCH 31 pg 25 - 32 pg
MCHC 33 g/dl 28 - 36 g/dl
RDW 12 % 8 - 12 %
Platelet Count 1.65 lakhs/cumm 1.5 - 4.5 Lakhs/cumm
Total WBC Count 5,800 /cumm 4,000 - 11,000/cumm
Neutrophils 44 % 40 - 75 %
Lymphocytes 51 % 20 - 40 %
Eosinophils 02 % 01 - 06 %
Monocytes 03 % 02 - 10 %
Basophils 00 % 00 - 1.5 %"""

    report = parse_lab_report(text)
    assert len(report.results) == 14
    assert report.unreadable == []

    statuses = {r.name: r.status for r in report.results}
    assert statuses["Lymphocytes"] == "High"
    for name, status in statuses.items():
        if name != "Lymphocytes":
            assert status == "In range", f"Expected {name} In range, got {status}"


def test_unit_after_range_only():
    r = parse_lab_line("Haemoglobin 13.6 11 - 17 gm/dl")
    assert r is not None
    assert r.unit == "gm/dl"
    assert r.status == "In range"


def test_upto_range_and_inclusive_check():
    ok = parse_lab_line("Bilirubin 0.8 mg/dL upto 1.2 mg/dL")
    assert ok is not None and ok.status == "In range"

    high = parse_lab_line("Bilirubin 1.5 mg/dL up to 1.2")
    assert high is not None and high.status == "High"


def test_flags_h_l_star_and_table_columns():
    h = parse_lab_line("Glucose\t145\tH\tmg/dL\t70 - 99")
    assert h is not None and h.status == "High"

    l = parse_lab_line("Hemoglobin    9.8 *    g/dL    12.0 - 15.5")
    assert l is not None and l.status == "Low"

    trailing = parse_lab_line("Lymphocytes   51 %   20 - 40 %   H")
    assert trailing is not None and trailing.status == "High"


def test_indian_and_western_number_commas():
    indian = parse_lab_line("Platelets 1,25,000 /cumm 1,50,000 - 4,50,000 /cumm")
    assert indian is not None
    assert indian.value == 125000.0
    assert indian.status == "Low"

    western = parse_lab_line("Platelets 1,250,000 /cumm 150,000 - 450,000 /cumm")
    assert western is not None
    assert western.value == 1250000.0
    assert western.status == "High"


def test_word_results_never_guess_status():
    pos = parse_lab_line("Dengue NS1 Positive")
    assert pos is not None
    assert pos.value is None
    assert pos.value_text == "Positive"
    assert pos.status == "Word result"

    neg = parse_lab_line("HIV Ag/Ab Non-reactive")
    assert neg is not None
    assert neg.status == "Word result"


def test_age_or_sex_dependent_range_asks_user_to_check():
    r = parse_lab_line("Hemoglobin 12.8 g/dL Male: 13.0 - 17.0, Female: 12.0 - 15.5")
    assert r is not None
    assert r.status == "Check range"
    assert r.doctor_question is not None


def test_multiline_range_asks_user_to_check():
    text = """Hemoglobin 12.8 g/dL
Male: 13.0 - 17.0 g/dL
Female: 12.0 - 15.5 g/dL
"""
    report = parse_lab_report(text)
    assert len(report.results) == 1
    assert report.results[0].status == "Check range"
    assert report.unreadable == []


def test_unit_mismatch_does_not_convert_or_assign_status():
    r = parse_lab_line("Glucose 6.2 mmol/L 70 - 99 mg/dL")
    assert r is not None
    assert r.status == "Check units"
    assert "did not convert" in r.explanation.lower()


def test_multiline_serum_urea_skips_method_line():
    text = """SERUM UREA
Method : Urease/Cobas Pure
28 mg/dL
15 - 45 mg/dL
"""
    report = parse_lab_report(text)
    assert len(report.results) == 1
    assert report.unreadable == []
    res = report.results[0]
    assert res.name == "SERUM UREA"
    assert res.value == 28.0
    assert res.unit == "mg/dL"
    assert res.status == "In range"
    assert all("Method" not in r.name for r in report.results)


def test_method_line_alone_is_never_a_test():
    report = parse_lab_report("Method : Urease/Cobas Pure")
    assert report.results == []
    assert report.unreadable == []


def test_multiline_banded_cholesterol_borderline():
    text = """TOTAL CHOLESTEROL 218 mg/dL
Desirable <200
Borderline 200-240
High >240
"""
    report = parse_lab_report(text)
    assert len(report.results) == 1
    assert report.unreadable == []
    res = report.results[0]
    assert res.name == "TOTAL CHOLESTEROL"
    assert res.value == 218.0
    assert res.status == "Borderline"
    assert res.band_label == "Borderline"


def test_inline_banded_cholesterol_high_and_normal():
    high = parse_lab_report("Total Cholesterol 255 mg/dL Desirable <200 | Borderline 200-240 | High >240")
    assert len(high.results) == 1
    assert high.results[0].status == "High"

    normal = parse_lab_report("Total Cholesterol 180 mg/dL Desirable <200 | Borderline 200-240 | High >240")
    assert len(normal.results) == 1
    assert normal.results[0].status == "In range"


def test_missing_range_row_gives_could_not_check_with_reason():
    from labs import StructuredLabRow, evaluate_structured_row

    res = evaluate_structured_row(StructuredLabRow(name="SERUM UREA", value="52", unit="mg/dL"))
    assert res.status == "Check range"
    assert res.status_reason is not None
    assert "missing" in res.status_reason.lower()


def test_ldl_74_matches_optimal_less_than_100_band():
    from labs import RangeBand, StructuredLabRow, evaluate_structured_row

    # 1. Multiline text report
    text = """SERUM LDL CHOLESTEROL 74 mg/dL
Optimal <100
Near optimal 100-129
Borderline high 130-159
High 160-189
Very high >=190
"""
    report = parse_lab_report(text)
    assert len(report.results) == 1
    assert report.results[0].status == "In range"
    assert report.results[0].band_label == "Optimal"

    # 2. Structured row with unit attached in limits ("<100 mg/dL")
    res_unit = evaluate_structured_row(
        StructuredLabRow(
            name="LDL Cholesterol",
            value="74",
            unit="mg/dL",
            range_bands=(
                RangeBand(label="Optimal", limits="<100 mg/dL"),
                RangeBand(label="Near optimal", limits="100-129 mg/dL"),
            ),
        )
    )
    assert res_unit.status == "In range"
    assert res_unit.band_label == "Optimal"

    # 3. Structured row where Gemini put limit inside label and left limits empty
    res_merged = evaluate_structured_row(
        StructuredLabRow(
            name="LDL Cholesterol",
            value="74",
            unit="mg/dL",
            range_bands=(RangeBand(label="Optimal <100", limits=""),),
        )
    )
    assert res_merged.status == "In range"
    assert res_merged.band_label == "Optimal"
