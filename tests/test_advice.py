"""Tests for advice.py safety rules and exact required wording."""

from advice import (
    CHECK_NEXT_STEP,
    EMERGENCY_NOTICE,
    GENERAL_HIGH_ADVICE,
    GENERAL_LOW_ADVICE,
    GENERAL_NORMAL_ADVICE,
    HIGH_NEXT_STEP,
    LOW_NEXT_STEP,
    NORMAL_NEXT_STEP,
    TEST_ADVICE,
    UNKNOWN_TEST_MEASURES,
    get_result_advice,
)


_FORBIDDEN_PHRASES = (
    "you are healthy",
    "nothing to worry about",
    "take medicine",
    "supplement",
    "vitamin pill",
    "dosage",
    "dose of",
    "eat more",
    "eat less",
    "low-carb diet",
    "keto",
)


def _all_advice_strings() -> list[str]:
    strings = [
        EMERGENCY_NOTICE,
        GENERAL_HIGH_ADVICE,
        GENERAL_LOW_ADVICE,
        GENERAL_NORMAL_ADVICE,
        HIGH_NEXT_STEP,
        LOW_NEXT_STEP,
        NORMAL_NEXT_STEP,
        CHECK_NEXT_STEP,
        UNKNOWN_TEST_MEASURES,
    ]
    for measures, high_msg, low_msg in TEST_ADVICE.values():
        strings.extend([measures, high_msg, low_msg])
    return strings


def test_emergency_notice_exact_text():
    assert EMERGENCY_NOTICE == (
        "If you have severe symptoms such as chest pain, trouble breathing, "
        "fainting or heavy bleeding, get emergency care now (in India call 112)."
    )


def test_no_forbidden_claims_or_recommendations():
    for text in _all_advice_strings():
        lowered = text.lower()
        for bad in _FORBIDDEN_PHRASES:
            assert bad not in lowered, f"Forbidden phrase {bad!r} found in: {text!r}"


def test_exact_high_advice():
    expected = (
        "This value is above the range on your report. Show it to a doctor, mention any "
        "symptoms, and ask if you need a repeat or follow-up test. Don't start or stop any "
        "medicine on your own."
    )
    assert get_result_advice("Lymphocytes", "High").what_you_can_do == expected
    assert get_result_advice("UnlistedMarkerX", "High").what_you_can_do == expected
    assert get_result_advice("UnlistedMarkerX", "High").what_it_measures == UNKNOWN_TEST_MEASURES
    assert "no cause information" in get_result_advice("UnlistedMarkerX", "High").what_this_may_mean.lower()


def test_borderline_and_new_test_panels_have_reviewed_advice():
    from advice import BORDERLINE_NEXT_STEP

    chol = get_result_advice("Total Cholesterol", "Borderline")
    assert chol.what_you_can_do == BORDERLINE_NEXT_STEP
    assert "cholesterol" in chol.what_it_measures.lower()
    assert "cannot diagnose" in chol.what_this_may_mean.lower()

    for name in ("SERUM UREA", "Serum Creatinine", "Sodium", "Potassium", "Albumin", "Total Protein", "Calcium", "Magnesium", "Triglycerides"):
        adv = get_result_advice(name, "High")
        assert adv.what_it_measures != UNKNOWN_TEST_MEASURES, f"Missing advice entry for {name}"


def test_normalises_spaced_lipid_names_and_keeps_ratios_separate():
    total = get_result_advice("SERUM CHOLESTEROL TOTAL", "High")
    assert "combined amount of cholesterol" in total.what_it_measures.lower()

    hdl = get_result_advice("SERUM H D L CHOLESTEROL", "Low")
    assert "carry excess cholesterol away" in hdl.what_it_measures.lower()

    ldl = get_result_advice("SERUM L D L CHOLESTEROL", "High")
    assert "build up in blood vessels" in ldl.what_it_measures.lower()

    # Ratios and non-HDL must NOT falsely match HDL, LDL, or Total Cholesterol
    for ratio_name in ("LDL/HDL RATIO", "TOTAL CHOL / HDL RATIO", "CHOL/HDL RATIO", "NON-HDL CHOLESTEROL"):
        adv = get_result_advice(ratio_name, "High")
        assert adv.what_it_measures == UNKNOWN_TEST_MEASURES, f"{ratio_name} should stay separate"
        assert "no cause information" in adv.what_this_may_mean.lower()


def test_exact_low_advice():
    expected = (
        "This value is below the range on your report. Show it to a doctor, mention any "
        "symptoms, and ask if you need a repeat or follow-up test. Don't start or stop any "
        "medicine on your own."
    )
    assert get_result_advice("Hemoglobin", "Low").what_you_can_do == expected
    assert get_result_advice("UnlistedMarkerX", "Low").what_you_can_do == expected
    assert get_result_advice("UnlistedMarkerX", "Low").what_it_measures == UNKNOWN_TEST_MEASURES


def test_exact_normal_advice():
    expected = (
        "This value is within the range on your report. If you feel unwell, still see a doctor."
    )
    assert get_result_advice("Haemoglobin", "In range").what_you_can_do == expected
    assert get_result_advice("UnlistedMarkerX", "In range").what_you_can_do == expected


def test_exact_could_not_check_advice():
    expected = "Check this line on your original report and ask your doctor."
    for status in ("Word result", "Check range", "Check units"):
        adv = get_result_advice("Hemoglobin", status)
        assert adv.what_you_can_do == expected
        assert "could not assign" in adv.what_this_may_mean.lower()


def test_lab_result_card_shows_what_you_can_do_without_tapping():
    from labs import parse_lab_line
    from main import _lab_result_card

    result = parse_lab_line("Lymphocytes 51 % 20 - 40 %")
    assert result is not None
    card = _lab_result_card(result)

    texts: list[str] = []

    def collect(ctrl):
        val = getattr(ctrl, "value", None)
        if isinstance(val, str) and val:
            texts.append(val)
        content = getattr(ctrl, "content", None)
        if content is not None:
            collect(content)
        for child in getattr(ctrl, "controls", None) or []:
            collect(child)

    collect(card)
    joined = "\n".join(texts)
    assert "What you can do:" in joined
    assert HIGH_NEXT_STEP in joined


def test_main_analyze_flow_populates_emergency_and_card_advice_controls():
    import flet as ft
    import main as app_main

    class _FakePage:
        def __init__(self):
            self.title = ""
            self.theme_mode = None
            self.theme = None
            self.bgcolor = None
            self.padding = None
            self.services = []
            self.controls = []
            self.dialogs = []
            self.update_calls = 0

        def add(self, *controls):
            self.controls.extend(controls)

        def update(self):
            self.update_calls += 1

        def show_dialog(self, dlg):
            self.dialogs.append(dlg)

        def run_task(self, *args, **kwargs):
            pass

    def _walk(ctrl):
        yield ctrl
        content = getattr(ctrl, "content", None)
        if content is not None:
            yield from _walk(content)
        for child in getattr(ctrl, "controls", None) or []:
            yield from _walk(child)

    page = _FakePage()
    app_main.main(page)

    all_controls = [c for root in page.controls for c in _walk(root)]
    buttons = {
        getattr(c, "content", None): c
        for c in all_controls
        if isinstance(c, (ft.Button, ft.OutlinedButton))
    }
    report_field = next(
        c for c in all_controls
        if isinstance(c, ft.TextField) and "Lab report lines" in (c.label or "")
    )
    report_field.value = (
        "Lymphocytes 51 % 20 - 40 %\n"
        "Hemoglobin 10.2 g/dL 12.0 - 15.5\n"
        "TSH 2.1 mIU/L 0.4 - 4.0\n"
        "Dengue NS1 Positive"
    )

    analyze_btn = buttons["Analyze report"]
    analyze_btn.on_click(ft.ControlEvent(control=analyze_btn, name="click", data=None))

    # Re-walk after analyze
    after_texts = [
        c.value for root in page.controls for c in _walk(root)
        if isinstance(c, ft.Text) and isinstance(c.value, str)
    ]
    joined = "\n".join(after_texts)
    assert EMERGENCY_NOTICE in joined
    assert HIGH_NEXT_STEP in joined
    assert LOW_NEXT_STEP in joined
    assert NORMAL_NEXT_STEP in joined
    assert CHECK_NEXT_STEP in joined
    assert joined.count("What you can do:") == 4


def test_take_photo_and_upload_handlers_and_file_picker_setup():
    import inspect
    import flet as ft
    import main as app_main

    class _FakePage:
        def __init__(self):
            self.title = ""
            self.theme_mode = None
            self.theme = None
            self.bgcolor = None
            self.padding = None
            self.services = []
            self.controls = []

        def add(self, *controls):
            self.controls.extend(controls)

        def update(self):
            pass

        def show_dialog(self, dlg):
            pass

    def _walk(ctrl):
        yield ctrl
        content = getattr(ctrl, "content", None)
        if content is not None:
            yield from _walk(content)
        for child in getattr(ctrl, "controls", None) or []:
            yield from _walk(child)

    page = _FakePage()
    app_main.main(page)

    # No leftover shared FilePicker instance pre-registered at startup
    assert not any(isinstance(s, ft.FilePicker) for s in page.services)

    all_controls = [c for root in page.controls for c in _walk(root)]
    buttons = {
        getattr(c, "content", None): c
        for c in all_controls
        if isinstance(c, (ft.Button, ft.OutlinedButton))
    }
    assert inspect.iscoroutinefunction(buttons["Take photo"].on_click)
    assert inspect.iscoroutinefunction(buttons["Upload report"].on_click)


def test_picker_uses_bytes_only_and_clears_loading_on_cancel(monkeypatch):
    import asyncio
    import flet as ft
    import main as app_main

    class _FakePage:
        def __init__(self):
            self.title = ""
            self.theme_mode = None
            self.theme = None
            self.bgcolor = None
            self.padding = None
            self.services = []
            self.controls = []

        def add(self, *controls):
            self.controls.extend(controls)

        def update(self):
            pass

        def show_dialog(self, dlg):
            pass

    def _walk(ctrl):
        yield ctrl
        content = getattr(ctrl, "content", None)
        if content is not None:
            yield from _walk(content)
        for child in getattr(ctrl, "controls", None) or []:
            yield from _walk(child)

    calls = []

    class _FakeFilePicker:
        async def pick_files(self, **kwargs):
            calls.append(kwargs)
            return []

    monkeypatch.setattr(ft, "FilePicker", _FakeFilePicker)

    page = _FakePage()
    app_main.main(page)

    all_controls = [c for root in page.controls for c in _walk(root)]
    buttons = {
        getattr(c, "content", None): c
        for c in all_controls
        if isinstance(c, (ft.Button, ft.OutlinedButton))
    }
    upload_btn = buttons["Upload report"]
    photo_btn = buttons["Take photo"]

    asyncio.run(upload_btn.on_click(ft.ControlEvent(control=upload_btn, name="click", data=None)))
    assert calls[-1] == {"with_data": True}

    asyncio.run(photo_btn.on_click(ft.ControlEvent(control=photo_btn, name="click", data=None)))
    assert calls[-1] == {"with_data": True}

    rings = [c for c in all_controls if isinstance(c, ft.ProgressRing)]
    assert all(not r.visible for r in rings)
