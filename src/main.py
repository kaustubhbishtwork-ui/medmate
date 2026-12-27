"""MedMate — mobile-friendly Flet app for understanding lab reports and organising medicines.

No login, no persistence of patient data.
Not medical advice. Does not diagnose or prescribe.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import flet as ft
import flet_camera as fc
import flet_permission_handler as ph

from advice import EMERGENCY_NOTICE, get_result_advice
from labs import (
    SAMPLE_LAB_REPORT,
    LabReport,
    LabResult,
    RangeBand,
    StructuredLabRow,
    evaluate_rows,
    parse_lab_report,
)
from meds import (
    ALL_TIME_SLOTS,
    DEFAULT_SLOT_TIMES,
    SAMPLE_MEDICINES,
    MedicineEntry,
    TimeSlot,
    build_schedule,
    edit_medicine_entry,
    generate_ics,
    parse_medicines,
)
from scanner import (
    ScanError,
    SelectedReportFile,
    extract_report_text,
    extract_text_from_pdf,
    BACKEND_URL,
    log_step,
    validate_and_load_file,
)

FOOD_OPTIONS = [
    "Not specified",
    "Before food",
    "After food",
    "With food",
    "Empty stomach",
]

# High-contrast accessible palette paired with text labels and icons.
_STATUS_STYLE: dict[str, tuple[str, str, ft.IconData]] = {
    "Low": (ft.Colors.BLUE_800, ft.Colors.BLUE_50, ft.Icons.ARROW_DOWNWARD_ROUNDED),
    "High": (ft.Colors.RED_800, ft.Colors.RED_50, ft.Icons.ARROW_UPWARD_ROUNDED),
    "Borderline": (ft.Colors.AMBER_900, ft.Colors.AMBER_50, ft.Icons.PRIORITY_HIGH_ROUNDED),
    "In range": (ft.Colors.GREEN_800, ft.Colors.GREEN_50, ft.Icons.CHECK_CIRCLE_OUTLINE_ROUNDED),
    "Word result": (ft.Colors.TEAL_900, ft.Colors.TEAL_50, ft.Icons.TEXT_SNIPPET_OUTLINED),
    "Check range": (ft.Colors.ORANGE_900, ft.Colors.ORANGE_50, ft.Icons.HELP_OUTLINE_ROUNDED),
    "Check units": (ft.Colors.PURPLE_900, ft.Colors.PURPLE_50, ft.Icons.COMPARE_ARROWS_ROUNDED),
}


def _status_badge(label: str, fg: str, bg: str, icon: ft.IconData) -> ft.Container:
    return ft.Container(
        bgcolor=bg,
        border=ft.Border.all(1, fg),
        border_radius=16,
        padding=ft.Padding.symmetric(horizontal=10, vertical=4),
        content=ft.Row(
            tight=True,
            spacing=4,
            controls=[
                ft.Icon(icon=icon, color=fg, size=15),
                ft.Text(label, color=fg, weight=ft.FontWeight.BOLD, size=13),
            ],
        ),
    )


def _disclaimer_banner() -> ft.Container:
    return ft.Container(
        bgcolor=ft.Colors.AMBER_50,
        border=ft.Border.all(1, ft.Colors.AMBER_700),
        border_radius=10,
        padding=ft.Padding.symmetric(horizontal=12, vertical=8),
        margin=ft.Margin.only(left=12, right=12, top=8, bottom=4),
        content=ft.Row(
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.START,
            controls=[
                ft.Icon(icon=ft.Icons.INFO_OUTLINE_ROUNDED, color=ft.Colors.AMBER_900, size=20),
                ft.Text(
                    "Not medical advice — for understanding and organisation only. "
                    "Do not enter personal details. Nothing is stored. "
                    "Photos and scanned PDFs are sent via MedMate on Render to Google's Gemini API only after your consent.",
                    color=ft.Colors.AMBER_900,
                    size=13,
                    weight=ft.FontWeight.W_500,
                    expand=True,
                ),
            ],
        ),
    )


def _summary_chip(label: str, count: int, fg: str, bg: str) -> ft.Container:
    return ft.Container(
        bgcolor=bg,
        border_radius=12,
        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
        content=ft.Text(
            f"{label}: {count}",
            color=fg,
            size=13,
            weight=ft.FontWeight.BOLD,
        ),
    )


def _emergency_banner() -> ft.Container:
    return ft.Container(
        bgcolor=ft.Colors.RED_50,
        border=ft.Border.all(1, ft.Colors.RED_700),
        border_radius=10,
        padding=ft.Padding.symmetric(horizontal=12, vertical=8),
        content=ft.Row(
            spacing=8,
            vertical_alignment=ft.CrossAxisAlignment.START,
            controls=[
                ft.Icon(icon=ft.Icons.EMERGENCY_OUTLINED, color=ft.Colors.RED_900, size=20),
                ft.Text(
                    EMERGENCY_NOTICE,
                    color=ft.Colors.RED_900,
                    size=13,
                    weight=ft.FontWeight.W_600,
                    expand=True,
                ),
            ],
        ),
    )


def _summary_group(title: str, names: list[str], fg: str, bg: str) -> ft.Container:
    return ft.Container(
        bgcolor=bg,
        border=ft.Border.all(1, fg),
        border_radius=10,
        padding=ft.Padding.symmetric(horizontal=12, vertical=8),
        content=ft.Column(
            spacing=4,
            controls=[
                ft.Text(f"{title} ({len(names)})", color=fg, size=14, weight=ft.FontWeight.BOLD),
                ft.Text(
                    ", ".join(names),
                    color=ft.Colors.BLUE_GREY_900,
                    size=13,
                ),
            ],
        ),
    )


def _build_report_summary(report: LabReport) -> ft.Control:
    high_names = [r.name for r in report.results if r.status == "High"]
    borderline_names = [r.name for r in report.results if r.status == "Borderline"]
    low_names = [r.name for r in report.results if r.status == "Low"]
    normal_names = [r.name for r in report.results if r.status == "In range"]
    check_names = [
        f"{r.name} ({r.status_reason})" if r.status_reason else r.name
        for r in report.results
        if r.status not in ("High", "Borderline", "Low", "In range")
    ]
    check_names.extend(f"Unreadable: {line}" for line in report.unreadable)

    groups: list[ft.Control] = []
    if high_names:
        groups.append(_summary_group("High", high_names, ft.Colors.RED_800, ft.Colors.RED_50))
    if borderline_names:
        groups.append(
            _summary_group("Borderline", borderline_names, ft.Colors.AMBER_900, ft.Colors.AMBER_50)
        )
    if low_names:
        groups.append(_summary_group("Low", low_names, ft.Colors.BLUE_800, ft.Colors.BLUE_50))
    if normal_names:
        groups.append(
            _summary_group(
                "Normal (within range)",
                normal_names,
                ft.Colors.GREEN_800,
                ft.Colors.GREEN_50,
            )
        )
    if check_names:
        groups.append(
            _summary_group(
                "Could not check",
                check_names,
                ft.Colors.ORANGE_900,
                ft.Colors.ORANGE_50,
            )
        )

    if not groups:
        return ft.Container()
    return ft.Column(spacing=8, controls=groups)


def _lab_result_card(result: LabResult) -> ft.Container:
    fg, bg, icon = _STATUS_STYLE[result.status]
    value_str = f"{result.value_text} {result.unit}".strip()
    display_status = "Normal (within range)" if result.status == "In range" else result.status
    adv = get_result_advice(result.name, result.status)
    return ft.Card(
        content=ft.Container(
            padding=12,
            content=ft.Column(
                tight=True,
                spacing=6,
                controls=[
                    ft.Text(f"{result.name}: {value_str}", weight=ft.FontWeight.BOLD),
                    ft.Text(f"Status: {display_status}"),
                    ft.Text(f"What it measures: {adv.what_it_measures}"),
                    ft.Text(f"What it may mean: {adv.what_this_may_mean}"),
                    ft.Text(f"What you can do: {adv.what_you_can_do}"),
                ],
            ),
        )
    )

    controls: list[ft.Control] = [
        ft.Row(
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            wrap=True,
            spacing=8,
            controls=[
                ft.Text(
                    result.name,
                    size=17,
                    weight=ft.FontWeight.BOLD,
                    color=ft.Colors.TEAL_900,
                    expand=True,
                ),
                _status_badge(display_status, fg, bg, icon),
            ],
        ),
        ft.Text(
            f"Result: {value_str}   •   Report range: {result.range_text}",
            size=15,
            weight=ft.FontWeight.W_500,
            color=ft.Colors.BLUE_GREY_900,
        ),
        *(
            [
                ft.Text(
                    f"Reason: {result.status_reason}",
                    size=13,
                    color=ft.Colors.ORANGE_900,
                    italic=True,
                )
            ]
            if result.status_reason and result.status not in ("High", "Low", "In range")
            else []
        ),
        ft.Column(
            spacing=2,
            controls=[
                ft.Text("What it measures", size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.TEAL_900),
                ft.Text(adv.what_it_measures, size=14, color=ft.Colors.BLUE_GREY_800),
            ],
        ),
        ft.Column(
            spacing=2,
            controls=[
                ft.Text("What this may mean", size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.TEAL_900),
                ft.Text(adv.what_this_may_mean, size=14, color=ft.Colors.BLUE_GREY_800),
            ],
        ),
        ft.Container(
            bgcolor=ft.Colors.TEAL_50,
            border_radius=8,
            padding=ft.Padding.all(10),
            border=ft.Border.all(1, ft.Colors.TEAL_200),
            content=ft.Column(
                spacing=2,
                controls=[
                    ft.Text("What you can do", size=13, weight=ft.FontWeight.BOLD, color=ft.Colors.TEAL_900),
                    ft.Text(adv.what_you_can_do, size=14, color=ft.Colors.TEAL_900),
                ],
            ),
        ),
    ]

    return ft.Container(
        bgcolor=ft.Colors.WHITE,
        border=ft.Border.all(1, ft.Colors.TEAL_100),
        border_radius=12,
        padding=ft.Padding.all(14),
        content=ft.Column(spacing=8, controls=controls),
    )


def _unreadable_card(lines: list[str]) -> ft.Container:
    return ft.Container(
        bgcolor=ft.Colors.ORANGE_50,
        border=ft.Border.all(1, ft.Colors.ORANGE_700),
        border_radius=12,
        padding=ft.Padding.all(14),
        content=ft.Column(
            spacing=6,
            controls=[
                ft.Row(
                    spacing=6,
                    controls=[
                        ft.Icon(
                            icon=ft.Icons.WARNING_AMBER_ROUNDED,
                            color=ft.Colors.ORANGE_900,
                            size=20,
                        ),
                        ft.Text(
                            f"Unreadable lines ({len(lines)}) — not skipped silently",
                            size=15,
                            weight=ft.FontWeight.BOLD,
                            color=ft.Colors.ORANGE_900,
                            expand=True,
                        ),
                    ],
                ),
                ft.Text(
                    "Check formatting: Name Value Unit Range "
                    "(e.g. Hemoglobin 10.2 g/dL 12.0 - 15.5).",
                    size=13,
                    color=ft.Colors.ORANGE_900,
                ),
                *[
                    ft.Text(f"• {line}", size=14, color=ft.Colors.BLUE_GREY_900)
                    for line in lines
                ],
            ],
        ),
    )


def main(page: ft.Page) -> None:
    page.title = "MedMate"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.theme = ft.Theme(color_scheme_seed=ft.Colors.TEAL)
    page.bgcolor = ft.Colors.GREY_50
    page.padding = 0

    def notify(message: str, is_error: bool = False) -> None:
        page.show_dialog(
            ft.SnackBar(
                content=ft.Text(message, color=ft.Colors.WHITE, size=14),
                bgcolor=ft.Colors.RED_700 if is_error else ft.Colors.TEAL_800,
            )
        )

    # ------------------------------------------------------------------
    # SCREEN 1: My report (scanning + manual entry + confirmation gate)
    # ------------------------------------------------------------------
    selected_file: list[SelectedReportFile | None] = [None]
    extracted_rows: list[StructuredLabRow] = []
    extracted_unreadable: list[str] = []
    requires_confirm: list[bool] = [False]
    last_source_is_photo: list[bool] = [False]

    def _sync_analyze_button() -> None:
        analyze_button.disabled = requires_confirm[0] and not bool(report_confirm_cb.value)

    def _on_report_text_change(_: ft.ControlEvent) -> None:
        # Switching to manual text edit clears structured override
        extracted_rows.clear()
        extracted_unreadable.clear()
        rows_editor_col.visible = False
        if requires_confirm[0] and report_confirm_cb.value:
            report_confirm_cb.value = False
        _sync_analyze_button()
        page.update()

    report_input = ft.TextField(
        label="Lab report lines (one test per line — editable)",
        hint_text="Hemoglobin 10.2 g/dL 12.0 - 15.5\nTotal Cholesterol 185 mg/dL < 200",
        multiline=True,
        min_lines=5,
        max_lines=10,
        text_size=15,
        border_color=ft.Colors.TEAL_400,
        focused_border_color=ft.Colors.TEAL_800,
        bgcolor=ft.Colors.WHITE,
        on_change=_on_report_text_change,
    )
    report_confirm_cb = ft.Checkbox(
        label="I have checked these extracted lines against the original report",
        value=False,
        active_color=ft.Colors.TEAL_700,
        visible=False,
    )

    def _on_report_confirm_change(_: ft.ControlEvent) -> None:
        _sync_analyze_button()
        page.update()

    report_confirm_cb.on_change = _on_report_confirm_change

    analyze_button = ft.Button(
        content="Analyze report",
        icon=ft.Icons.ANALYTICS_OUTLINED,
        bgcolor=ft.Colors.TEAL_700,
        color=ft.Colors.WHITE,
    )

    scan_status_text = ft.Text("", size=13, color=ft.Colors.BLUE_GREY_800, visible=False)
    scan_progress = ft.ProgressRing(width=18, height=18, stroke_width=2, visible=False)
    preview_host = ft.Column(spacing=8, visible=False)
    rows_editor_col = ft.Column(spacing=8, visible=False)

    def _render_rows_editor() -> None:
        if not extracted_rows:
            rows_editor_col.controls = []
            rows_editor_col.visible = False
            return

        def _make_row_card(idx: int) -> ft.Container:
            row = extracted_rows[idx]
            bands_str = (
                " | ".join(f"{b.label} {b.limits}".strip() for b in row.range_bands)
                if row.range_bands
                else row.reference_range
            )

            def _update_row(
                *,
                name: str | None = None,
                value: str | None = None,
                unit: str | None = None,
                range_or_bands: str | None = None,
            ) -> None:
                cur = extracted_rows[idx]
                new_ref = cur.reference_range
                new_bands = cur.range_bands
                if range_or_bands is not None:
                    text = range_or_bands.strip()
                    if "|" in text:
                        parsed_bands: list[RangeBand] = []
                        for part in text.split("|"):
                            p = part.strip()
                            if not p:
                                continue
                            # Split trailing limit token
                            tokens = p.rsplit(" ", 1)
                            if len(tokens) == 2:
                                parsed_bands.append(RangeBand(label=tokens[0].strip(), limits=tokens[1].strip()))
                            else:
                                parsed_bands.append(RangeBand(label=p, limits=""))
                        new_bands = tuple(parsed_bands)
                        new_ref = ""
                    else:
                        new_bands = ()
                        new_ref = text
                extracted_rows[idx] = StructuredLabRow(
                    name=cur.name if name is None else name.strip(),
                    value=cur.value if value is None else value.strip(),
                    unit=cur.unit if unit is None else unit.strip(),
                    reference_range=new_ref,
                    range_bands=new_bands,
                )
                if requires_confirm[0] and report_confirm_cb.value:
                    report_confirm_cb.value = False
                _sync_analyze_button()
                page.update()

            return ft.Container(
                bgcolor=ft.Colors.WHITE,
                border=ft.Border.all(1, ft.Colors.TEAL_100),
                border_radius=10,
                padding=ft.Padding.all(10),
                content=ft.Column(
                    spacing=6,
                    controls=[
                        ft.TextField(
                            label=f"Test #{idx + 1} name",
                            value=row.name,
                            text_size=14,
                            dense=True,
                            on_change=lambda e: _update_row(name=e.control.value or ""),
                        ),
                        ft.Row(
                            spacing=6,
                            controls=[
                                ft.TextField(
                                    label="Value",
                                    value=row.value,
                                    text_size=14,
                                    dense=True,
                                    expand=True,
                                    on_change=lambda e: _update_row(value=e.control.value or ""),
                                ),
                                ft.TextField(
                                    label="Unit",
                                    value=row.unit,
                                    text_size=14,
                                    dense=True,
                                    width=110,
                                    on_change=lambda e: _update_row(unit=e.control.value or ""),
                                ),
                            ],
                        ),
                        ft.TextField(
                            label="Reference range or bands (separate bands with |)",
                            value=bands_str,
                            text_size=13,
                            dense=True,
                            on_change=lambda e: _update_row(range_or_bands=e.control.value or ""),
                        ),
                    ],
                ),
            )

        rows_editor_col.controls = [
            ft.Text(
                f"Extracted tests ({len(extracted_rows)}) — check and edit before analyzing:",
                size=14,
                weight=ft.FontWeight.BOLD,
                color=ft.Colors.TEAL_900,
            ),
            *[_make_row_card(i) for i in range(len(extracted_rows))],
        ]
        rows_editor_col.visible = True

    def _set_scan_status(msg: str, is_error: bool = False) -> None:
        scan_status_text.value = msg
        scan_status_text.color = ft.Colors.RED_800 if is_error else ft.Colors.TEAL_900
        scan_status_text.visible = bool(msg)

    gemini_consent_cb = ft.Checkbox(
        label="I agree to send this image/PDF via MedMate on Render to Google's Gemini API to read the text.",
        value=False,
        active_color=ft.Colors.TEAL_700,
    )

    def _clear_selected_file() -> None:
        selected_file[0] = None
        gemini_consent_cb.value = False
        preview_host.controls = []
        preview_host.visible = False
        _set_scan_status("")
        page.update()

    async def capture_report():
        status = await ph.PermissionHandler().request(ph.Permission.CAMERA)
        if status != ph.PermissionStatus.GRANTED:
            raise PermissionError
        camera = fc.Camera(width=280, height=360)
        result = asyncio.get_running_loop().create_future()

        async def cancel(e):
            if not result.done():
                result.set_result([])

        async def capture(e):
            shutter.disabled = True
            page.update()
            try:
                data = await camera.take_picture()
                if not result.done():
                    result.set_result([ft.FilePickerFile(
                        id=0, name="report.jpg", size=len(data), bytes=data
                    )])
            except Exception as exc:
                if not result.done():
                    result.set_exception(exc)

        shutter = ft.Button("Capture", disabled=True, on_click=capture)
        dialog = ft.AlertDialog(
            modal=True, content=camera, on_dismiss=cancel,
            actions=[ft.TextButton("Cancel", on_click=cancel), shutter],
        )
        page.show_dialog(dialog)
        try:
            cameras = await camera.get_available_cameras()
            if not cameras:
                raise RuntimeError("Camera unavailable")
            rear = next((c for c in cameras
                         if c.lens_direction == fc.CameraLensDirection.BACK), cameras[0])
            await camera.initialize(rear, fc.ResolutionPreset.VERY_HIGH, enable_audio=False)
            shutter.disabled = False
            page.update()
            return await result
        finally:
            if dialog.open:
                page.pop_dialog()

    async def _pick_report_file(is_photo: bool) -> None:
        last_source_is_photo[0] = is_photo
        scan_progress.visible = True
        _set_scan_status("Opening camera..." if is_photo else "Opening file picker...")
        page.update()
        log_step(f"Picker opened: mode={'photo' if is_photo else 'upload'}")
        try:
            if is_photo and page.platform in (ft.PagePlatform.ANDROID, ft.PagePlatform.IOS):
                files = await capture_report()
            else:
                files = await ft.FilePicker().pick_files(with_data=True)
        except PermissionError:
            log_step("Picker permission denied")
            scan_progress.visible = False
            _set_scan_status(
                "Permission denied while opening your camera or files. "
                "Allow access in your phone settings, or type the lines manually.",
                is_error=True,
            )
            page.update()
            return
        except Exception as exc:
            log_step(f"Picker error: {type(exc).__name__}")
            scan_progress.visible = False
            _set_scan_status(
                f"Could not open the picker ({exc}). You can type the report lines manually.",
                is_error=True,
            )
            page.update()
            return

        if not files:
            log_step("Picker cancelled (no file selected)")
            scan_progress.visible = False
            _set_scan_status("")
            page.update()
            return

        picked = files[0]
        log_step("File selected")
        raw_bytes: bytes | None = picked.bytes
        if not raw_bytes:
            log_step("Bytes received: 0 (files[0].bytes was empty)")
            scan_progress.visible = False
            _set_scan_status(
                "Could not read the selected file's data from your phone. "
                "Please try selecting it again, or type the report lines manually.",
                is_error=True,
            )
            page.update()
            return

        log_step(f"Bytes received from picker: {len(raw_bytes)} bytes")

        try:
            loaded = validate_and_load_file(picked.name, raw_bytes)
        except ScanError as exc:
            scan_progress.visible = False
            _set_scan_status(str(exc), is_error=True)
            notify(str(exc), is_error=True)
            page.update()
            return

        scan_progress.visible = False
        selected_file[0] = loaded
        gemini_consent_cb.value = False
        _set_scan_status(
            ("Photo selected. Check the consent box below to scan." if BACKEND_URL
             else "Photo selected. Cloud scanning is unavailable. Enter values manually.")
            if loaded.is_image
            else f"PDF selected ({loaded.page_count or '?'} page(s)). Tap Extract text — text PDFs are read locally."
        )
        _render_preview()
        page.update()

    async def _on_extract_text(_: ft.ControlEvent) -> None:
        current = selected_file[0]
        if current is None:
            _set_scan_status("Please select a photo or PDF first.", is_error=True)
            page.update()
            return

        scan_progress.visible = True
        extract_button.disabled = True
        _set_scan_status("Reading report...")
        page.update()

        try:
            result = await asyncio.to_thread(
                extract_report_text,
                current,
                consent_given=bool(gemini_consent_cb.value),
            )
        except ScanError as exc:
            _set_scan_status(str(exc), is_error=True)
            notify(str(exc), is_error=True)
            scan_progress.visible = False
            extract_button.disabled = False
            page.update()
            return
        except Exception as exc:
            msg = f"Unexpected error while reading the report: {exc}"
            _set_scan_status(msg, is_error=True)
            notify(msg, is_error=True)
            scan_progress.visible = False
            extract_button.disabled = False
            page.update()
            return

        scan_progress.visible = False
        extract_button.disabled = False

        report_input.value = result.text
        extracted_rows.clear()
        extracted_rows.extend(result.rows)
        extracted_unreadable.clear()
        extracted_unreadable.extend(result.unreadable)
        _render_rows_editor()
        requires_confirm[0] = True
        report_confirm_cb.visible = True
        report_confirm_cb.value = False
        _sync_analyze_button()

        if result.source == "text_pdf":
            _set_scan_status(
                "Extracted locally from PDF (not sent to Google). "
                "Check every line against the original and tick the box before analyzing."
            )
        else:
            _set_scan_status(
                "Extracted with Gemini. Check every value against the original "
                "and tick the confirmation box before analyzing."
            )
        page.update()

    async def on_take_photo(_: ft.ControlEvent) -> None:
        await _pick_report_file(True)

    async def on_upload_report(_: ft.ControlEvent) -> None:
        await _pick_report_file(False)

    async def on_retake_report(_: ft.ControlEvent) -> None:
        await _pick_report_file(last_source_is_photo[0])
    extract_button = ft.Button(
        content="Extract text",
        icon=ft.Icons.DOCUMENT_SCANNER_OUTLINED,
        on_click=_on_extract_text,
        bgcolor=ft.Colors.TEAL_700,
        color=ft.Colors.WHITE,
    )

    def _render_preview() -> None:
        current = selected_file[0]
        if current is None:
            preview_host.controls = []
            preview_host.visible = False
            return

        visual: ft.Control
        if current.is_image:
            visual = ft.Column(controls=[
                ft.Text(f"Selected: {current.name}"),
                ft.Image(src=current.data, height=200, fit=ft.BoxFit.CONTAIN),
            ])
        else:
            pages_note = f"{current.page_count} page(s)" if current.page_count else "PDF"
            visual = ft.Container(
                bgcolor=ft.Colors.TEAL_50,
                border_radius=8,
                padding=ft.Padding.all(12),
                content=ft.Row(
                    spacing=10,
                    controls=[
                        ft.Icon(icon=ft.Icons.PICTURE_AS_PDF_OUTLINED, color=ft.Colors.TEAL_800, size=32),
                        ft.Column(
                            spacing=2,
                            expand=True,
                            controls=[
                                ft.Text(current.name, size=14, weight=ft.FontWeight.BOLD, color=ft.Colors.TEAL_900),
                                ft.Text(f"{pages_note} • {current.size_label}", size=13, color=ft.Colors.BLUE_GREY_700),
                            ],
                        ),
                    ],
                ),
            )

        # Show Gemini API inputs for images or PDFs that appear to have little/no embedded text
        needs_gemini_ui = current.is_image
        if current.is_pdf:
            try:
                needs_gemini_ui = len(extract_text_from_pdf(current.data)) < 25
            except ScanError:
                needs_gemini_ui = True

        controls: list[ft.Control] = [
            ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[
                    ft.Text("Selected report", size=14, weight=ft.FontWeight.BOLD, color=ft.Colors.TEAL_900),
                    ft.Text(f"{current.size_label}", size=12, color=ft.Colors.BLUE_GREY_600),
                ],
            ),
            visual,
            ft.Row(
                wrap=True,
                spacing=8,
                controls=[
                    ft.OutlinedButton(
                        content="Retake / replace",
                        icon=ft.Icons.REFRESH_ROUNDED,
                        on_click=on_retake_report,
                    ),
                    ft.TextButton(
                        content="Remove",
                        icon=ft.Icons.DELETE_OUTLINE_ROUNDED,
                        on_click=lambda _: _clear_selected_file(),
                    ),
                ],
            ),
        ]

        extract_button.disabled = needs_gemini_ui and not BACKEND_URL
        if needs_gemini_ui:
            configured = bool(BACKEND_URL)
            gemini_controls: list[ft.Control] = [
                ft.Text(
                    "Reading photos & scanned PDFs uses Google's Gemini API. "
                    "Your file is sent to Google only after you agree below.",
                    size=12,
                    color=ft.Colors.BLUE_GREY_900,
                ),
            ]
            if not configured:
                gemini_controls.append(
                    ft.Container(
                        bgcolor=ft.Colors.ORANGE_50,
                        border=ft.Border.all(1, ft.Colors.ORANGE_400),
                        border_radius=6,
                        padding=ft.Padding.all(8),
                        content=ft.Text(
                            "Cloud scanning is unavailable. Type the report lines manually below.",
                            size=12,
                            color=ft.Colors.ORANGE_900,
                        ),
                    )
                )
            else:
                gemini_controls.append(gemini_consent_cb)
            controls.append(
                ft.Container(
                    bgcolor=ft.Colors.BLUE_GREY_50,
                    border=ft.Border.all(1, ft.Colors.BLUE_GREY_200),
                    border_radius=8,
                    padding=ft.Padding.all(10),
                    content=ft.Column(
                        spacing=8,
                        controls=gemini_controls,
                    ),
                )
            )
        else:
            controls.append(
                ft.Text(
                    "Text PDF detected — text will be extracted locally on your device with pypdf (nothing sent to Google).",
                    size=12,
                    color=ft.Colors.GREEN_800,
                    weight=ft.FontWeight.W_500,
                )
            )

        controls.append(
            ft.Row(
                spacing=10,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                controls=[extract_button, scan_progress],
            )
        )

        preview_host.controls = [
            ft.Container(
                bgcolor=ft.Colors.WHITE,
                border=ft.Border.all(1, ft.Colors.TEAL_200),
                border_radius=12,
                padding=ft.Padding.all(12),
                content=ft.Column(spacing=10, controls=controls),
            )
        ]
        preview_host.visible = True

    report_summary = ft.Column(spacing=8)
    report_results_col = ft.Column(spacing=10)

    def render_report(report: LabReport) -> None:
        report_summary.controls = [_build_report_summary(report)]

        ordered_results = (
            [r for r in report.results if r.status == "High"]
            + [r for r in report.results if r.status == "Borderline"]
            + [r for r in report.results if r.status == "Low"]
            + [r for r in report.results if r.status == "In range"]
            + [r for r in report.results if r.status not in ("High", "Borderline", "Low", "In range")]
        )
        cards: list[ft.Control] = [_lab_result_card(r) for r in ordered_results]
        if report.unreadable:
            cards.append(_unreadable_card(report.unreadable))
        if not cards:
            cards.append(
                ft.Text(
                    "No lab lines found yet. Paste lines above or tap Load sample.",
                    size=15,
                    color=ft.Colors.BLUE_GREY_600,
                )
            )
        report_results_col.controls = cards
        page.update()
        log_step(
            f"Screen updated: results={len(report.results)}, unreadable={len(report.unreadable)}"
        )

    def on_analyze_report(_: ft.ControlEvent) -> None:
        if requires_confirm[0] and not report_confirm_cb.value:
            notify(
                "Please check the extracted lines against the original report and tick the confirmation box first.",
                is_error=True,
            )
            return
        if extracted_rows:
            evaluated = evaluate_rows(extracted_rows)
            render_report(
                LabReport(
                    results=evaluated.results,
                    unreadable=list(extracted_unreadable),
                    rows=evaluated.rows,
                )
            )
        else:
            render_report(parse_lab_report(report_input.value or ""))

    analyze_button.on_click = on_analyze_report

    def on_load_sample_report(_: ft.ControlEvent) -> None:
        extracted_rows.clear()
        extracted_unreadable.clear()
        _render_rows_editor()
        requires_confirm[0] = False
        report_confirm_cb.visible = False
        report_confirm_cb.value = False
        _sync_analyze_button()
        report_input.value = SAMPLE_LAB_REPORT.strip()
        render_report(parse_lab_report(report_input.value))

    def on_clear_report(_: ft.ControlEvent) -> None:
        report_input.value = ""
        extracted_rows.clear()
        extracted_unreadable.clear()
        _render_rows_editor()
        requires_confirm[0] = False
        report_confirm_cb.visible = False
        report_confirm_cb.value = False
        _sync_analyze_button()
        report_summary.controls = []
        report_results_col.controls = []
        _clear_selected_file()

    report_tab_view = ft.ListView(
        expand=True,
        padding=ft.Padding.all(14),
        spacing=12,
        controls=[
            ft.Text(
                "Scan or upload a lab report, or type lines manually. "
                "Results are checked only against the ranges printed on the report.",
                size=15,
                color=ft.Colors.BLUE_GREY_800,
            ),
            ft.Row(
                wrap=True,
                spacing=8,
                run_spacing=8,
                controls=[
                    ft.Button(
                        content="Take photo",
                        icon=ft.Icons.PHOTO_CAMERA_OUTLINED,
                        on_click=on_take_photo,
                        bgcolor=ft.Colors.TEAL_700,
                        color=ft.Colors.WHITE,
                    ),
                    ft.OutlinedButton(
                        content="Upload report",
                        icon=ft.Icons.UPLOAD_FILE_OUTLINED,
                        on_click=on_upload_report,
                    ),
                ],
            ),
            ft.Text(
                "Use Upload for an existing photo or PDF.",
                size=12,
                color=ft.Colors.BLUE_GREY_600,
            ),
            preview_host,
            scan_status_text,
            rows_editor_col,
            report_input,
            report_confirm_cb,
            ft.Row(
                wrap=True,
                spacing=8,
                run_spacing=8,
                controls=[
                    analyze_button,
                    ft.OutlinedButton(
                        content="Load sample",
                        icon=ft.Icons.SCIENCE_OUTLINED,
                        on_click=on_load_sample_report,
                    ),
                    ft.TextButton(
                        content="Clear",
                        on_click=on_clear_report,
                    ),
                ],
            ),
            report_summary,
            _emergency_banner(),
            report_results_col,
        ],
    )

    # ------------------------------------------------------------------
    # SCREEN 2: My medicines
    # ------------------------------------------------------------------
    med_entries: list[MedicineEntry] = []

    meds_input = ft.TextField(
        label="Paste medicines (one medicine per line)",
        hint_text="Tab Metformin 500 mg 1-0-1 after food x 30 days\nTab Paracetamol 500 mg SOS",
        multiline=True,
        min_lines=5,
        max_lines=10,
        text_size=15,
        border_color=ft.Colors.TEAL_400,
        focused_border_color=ft.Colors.TEAL_800,
        bgcolor=ft.Colors.WHITE,
    )
    meds_cards_col = ft.Column(spacing=12)
    schedule_col = ft.Column(spacing=10)

    def _parse_days(text: str | None) -> int | None:
        if not text:
            return None
        stripped = text.strip()
        if not stripped:
            return None
        try:
            days = int(stripped)
            return days if days > 0 else None
        except ValueError:
            return None

    async def on_export_ics(_: ft.ControlEvent) -> None:
        schedule = build_schedule(med_entries)
        total_items = sum(len(items) for items in schedule.values())
        if total_items == 0:
            notify(
                "Verify at least one medicine with time slots before exporting.",
                is_error=True,
            )
            return

        ics_bytes = generate_ics(med_entries).encode("utf-8")
        try:
            saved_path = await ft.FilePicker().save_file(
                dialog_title="Save MedMate reminders (.ics)",
                file_name="medmate_reminders.ics",
                file_type=ft.FilePickerFileType.CUSTOM,
                allowed_extensions=["ics"],
                src_bytes=ics_bytes,
            )
            if saved_path:
                notify(f"Saved calendar reminders: {saved_path}")
            else:
                notify("Export cancelled.")
        except Exception as exc:
            notify(f"Could not export .ics file: {exc}", is_error=True)

    export_button = ft.Button(
        content="Export calendar (.ics)",
        icon=ft.Icons.CALENDAR_MONTH_OUTLINED,
        on_click=on_export_ics,
        bgcolor=ft.Colors.TEAL_700,
        color=ft.Colors.WHITE,
        disabled=True,
    )

    def render_schedule() -> None:
        schedule = build_schedule(med_entries)
        total_items = sum(len(items) for items in schedule.values())
        export_button.disabled = total_items == 0

        if total_items == 0:
            schedule_col.controls = [
                ft.Container(
                    bgcolor=ft.Colors.TEAL_50,
                    border=ft.Border.all(1, ft.Colors.TEAL_200),
                    border_radius=10,
                    padding=ft.Padding.all(12),
                    content=ft.Text(
                        "No verified reminders yet. Edit any entry if needed, select its "
                        "times, and tick 'I have checked this against the prescription' "
                        "to see it in your schedule.",
                        size=14,
                        color=ft.Colors.TEAL_900,
                    ),
                )
            ]
            return

        buckets: list[ft.Control] = []
        for slot in ALL_TIME_SLOTS:
            items = schedule[slot]
            if not items:
                continue
            slot_time = DEFAULT_SLOT_TIMES[slot].strftime("%H:%M")
            rows: list[ft.Control] = []
            for item in items:
                details = [item.dose] if item.dose else []
                if item.food_timing and item.food_timing != "Not specified":
                    details.append(item.food_timing)
                if item.duration_days:
                    details.append(f"{item.duration_days} days")
                if item.slot_dose and item.slot_dose != "1":
                    details.append(f"qty: {item.slot_dose}")
                rows.append(
                    ft.Row(
                        spacing=8,
                        vertical_alignment=ft.CrossAxisAlignment.START,
                        controls=[
                            ft.Icon(icon=ft.Icons.MEDICATION_OUTLINED, color=ft.Colors.TEAL_700, size=20),
                            ft.Column(
                                spacing=2,
                                expand=True,
                                controls=[
                                    ft.Text(item.name, size=15, weight=ft.FontWeight.BOLD, color=ft.Colors.TEAL_900),
                                    ft.Text(" • ".join(details) if details else "Check dose", size=14, color=ft.Colors.BLUE_GREY_800),
                                ],
                            ),
                        ],
                    )
                )
            buckets.append(
                ft.Container(
                    bgcolor=ft.Colors.WHITE,
                    border=ft.Border.all(1, ft.Colors.TEAL_200),
                    border_radius=12,
                    padding=ft.Padding.all(12),
                    content=ft.Column(
                        spacing=8,
                        controls=[
                            ft.Text(
                                f"{slot} ({slot_time})",
                                size=16,
                                weight=ft.FontWeight.BOLD,
                                color=ft.Colors.TEAL_800,
                            ),
                            *rows,
                        ],
                    ),
                )
            )
        schedule_col.controls = buckets

    def _build_entry_card(idx: int) -> ft.Container:
        entry = med_entries[idx]

        # Badge reflects current verification/review status with words + colors
        if entry.verified and entry.time_slots:
            badge = _status_badge("Verified", ft.Colors.GREEN_800, ft.Colors.GREEN_50, ft.Icons.VERIFIED_OUTLINED)
        elif not entry.time_slots:
            badge = _status_badge("Needs review", ft.Colors.ORANGE_900, ft.Colors.ORANGE_50, ft.Icons.WARNING_AMBER_ROUNDED)
        else:
            badge = _status_badge("Unchecked", ft.Colors.BLUE_GREY_800, ft.Colors.BLUE_GREY_50, ft.Icons.PENDING_ACTIONS_OUTLINED)

        verify_cb = ft.Checkbox(
            label="I have checked this against the prescription",
            value=entry.verified,
            active_color=ft.Colors.TEAL_700,
        )

        def sync_badge_and_schedule() -> None:
            current = med_entries[idx]
            verify_cb.value = current.verified
            if current.verified and current.time_slots:
                card_badge_host.content = _status_badge(
                    "Verified", ft.Colors.GREEN_800, ft.Colors.GREEN_50, ft.Icons.VERIFIED_OUTLINED
                )
            elif not current.time_slots:
                card_badge_host.content = _status_badge(
                    "Needs review", ft.Colors.ORANGE_900, ft.Colors.ORANGE_50, ft.Icons.WARNING_AMBER_ROUNDED
                )
            else:
                card_badge_host.content = _status_badge(
                    "Unchecked", ft.Colors.BLUE_GREY_800, ft.Colors.BLUE_GREY_50, ft.Icons.PENDING_ACTIONS_OUTLINED
                )
            render_schedule()
            page.update()

        def apply_edit(**kwargs: object) -> None:
            med_entries[idx] = edit_medicine_entry(med_entries[idx], **kwargs)  # type: ignore[arg-type]
            sync_badge_and_schedule()

        def on_verify_change(e: ft.ControlEvent) -> None:
            checked = bool(e.control.value)
            if checked and not med_entries[idx].time_slots:
                notify(
                    "No time slots set for this medicine. We never guess times — "
                    "leave it unscheduled or choose times manually.",
                    is_error=True,
                )
            med_entries[idx] = replace(med_entries[idx], verified=checked)
            sync_badge_and_schedule()

        verify_cb.on_change = on_verify_change

        name_field = ft.TextField(
            label="Medicine name",
            value=entry.name,
            text_size=14,
            dense=True,
            on_change=lambda e: apply_edit(name=e.control.value or ""),
        )
        dose_field = ft.TextField(
            label="Dose",
            value=entry.dose,
            text_size=14,
            dense=True,
            expand=True,
            on_change=lambda e: apply_edit(dose=e.control.value or ""),
        )
        days_field = ft.TextField(
            label="Days",
            value=str(entry.duration_days) if entry.duration_days else "",
            text_size=14,
            dense=True,
            width=96,
            keyboard_type=ft.KeyboardType.NUMBER,
            on_change=lambda e: apply_edit(duration_days=_parse_days(e.control.value)),
        )
        food_dropdown = ft.Dropdown(
            label="Food timing",
            value=entry.food_timing if entry.food_timing in FOOD_OPTIONS else "Not specified",
            options=[ft.dropdown.Option(opt) for opt in FOOD_OPTIONS],
            text_size=14,
            dense=True,
            on_select=lambda e: apply_edit(food_timing=e.control.value or "Not specified"),
        )

        slot_checkboxes: list[ft.Control] = []
        for slot in ALL_TIME_SLOTS:
            def make_slot_handler(target_slot: TimeSlot):
                def on_slot_toggle(e: ft.ControlEvent) -> None:
                    current_slots = set(med_entries[idx].time_slots)
                    if e.control.value:
                        current_slots.add(target_slot)
                    else:
                        current_slots.discard(target_slot)
                    ordered = tuple(s for s in ALL_TIME_SLOTS if s in current_slots)
                    apply_edit(time_slots=ordered)
                return on_slot_toggle

            slot_checkboxes.append(
                ft.Checkbox(
                    label=slot,
                    value=slot in entry.time_slots,
                    active_color=ft.Colors.TEAL_700,
                    on_change=make_slot_handler(slot),
                )
            )

        card_badge_host = ft.Container(content=badge)

        card_controls: list[ft.Control] = [
            ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                wrap=True,
                spacing=8,
                controls=[
                    ft.Text(
                        f"{entry.frequency_label}",
                        size=13,
                        weight=ft.FontWeight.BOLD,
                        color=ft.Colors.TEAL_800,
                    ),
                    card_badge_host,
                ],
            ),
            ft.Text(
                f"Original: {entry.raw}",
                size=12,
                color=ft.Colors.BLUE_GREY_600,
                italic=True,
            ),
        ]

        if entry.review_reason:
            card_controls.append(
                ft.Container(
                    bgcolor=ft.Colors.ORANGE_50,
                    border=ft.Border.all(1, ft.Colors.ORANGE_400),
                    border_radius=8,
                    padding=ft.Padding.all(8),
                    content=ft.Text(
                        entry.review_reason,
                        size=13,
                        color=ft.Colors.ORANGE_900,
                    ),
                )
            )

        card_controls.extend(
            [
                name_field,
                ft.Row(spacing=8, controls=[dose_field, days_field]),
                food_dropdown,
                ft.Text(
                    "Times of day (leave blank for SOS/weekly/monthly):",
                    size=13,
                    weight=ft.FontWeight.W_500,
                    color=ft.Colors.BLUE_GREY_800,
                ),
                ft.Row(wrap=True, spacing=4, run_spacing=0, controls=slot_checkboxes),
                ft.Divider(height=1, color=ft.Colors.TEAL_100),
                verify_cb,
            ]
        )

        return ft.Container(
            bgcolor=ft.Colors.WHITE,
            border=ft.Border.all(1, ft.Colors.TEAL_100),
            border_radius=12,
            padding=ft.Padding.all(14),
            content=ft.Column(spacing=8, controls=card_controls),
        )

    def render_meds() -> None:
        if not med_entries:
            meds_cards_col.controls = [
                ft.Text(
                    "No medicines parsed yet. Paste lines above or tap Load sample.",
                    size=15,
                    color=ft.Colors.BLUE_GREY_600,
                )
            ]
        else:
            meds_cards_col.controls = [_build_entry_card(i) for i in range(len(med_entries))]
        render_schedule()
        page.update()

    def on_parse_meds(_: ft.ControlEvent) -> None:
        med_entries.clear()
        med_entries.extend(parse_medicines(meds_input.value or ""))
        render_meds()

    def on_load_sample_meds(_: ft.ControlEvent) -> None:
        meds_input.value = SAMPLE_MEDICINES.strip()
        med_entries.clear()
        med_entries.extend(parse_medicines(meds_input.value))
        render_meds()

    def on_clear_meds(_: ft.ControlEvent) -> None:
        meds_input.value = ""
        med_entries.clear()
        render_meds()

    meds_tab_view = ft.ListView(
        expand=True,
        padding=ft.Padding.all(14),
        spacing=12,
        controls=[
            ft.Text(
                "Review every medicine against your prescription before building a schedule.",
                size=15,
                color=ft.Colors.BLUE_GREY_800,
            ),
            meds_input,
            ft.Row(
                wrap=True,
                spacing=8,
                run_spacing=8,
                controls=[
                    ft.Button(
                        content="Parse medicines",
                        icon=ft.Icons.PLAYLIST_ADD_CHECK_ROUNDED,
                        on_click=on_parse_meds,
                        bgcolor=ft.Colors.TEAL_700,
                        color=ft.Colors.WHITE,
                    ),
                    ft.OutlinedButton(
                        content="Load sample",
                        icon=ft.Icons.MEDICATION_OUTLINED,
                        on_click=on_load_sample_meds,
                    ),
                    ft.TextButton(
                        content="Clear",
                        on_click=on_clear_meds,
                    ),
                ],
            ),
            ft.Text(
                "Entries to verify",
                size=17,
                weight=ft.FontWeight.BOLD,
                color=ft.Colors.TEAL_900,
            ),
            meds_cards_col,
            ft.Divider(height=16, color=ft.Colors.TEAL_200),
            ft.Row(
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                wrap=True,
                spacing=8,
                controls=[
                    ft.Text(
                        "Schedule by time of day",
                        size=17,
                        weight=ft.FontWeight.BOLD,
                        color=ft.Colors.TEAL_900,
                    ),
                    export_button,
                ],
            ),
            schedule_col,
        ],
    )

    # ------------------------------------------------------------------
    # APP SHELL: Header + Disclaimer + Two Tabs
    # ------------------------------------------------------------------
    header = ft.Container(
        bgcolor=ft.Colors.TEAL_700,
        padding=ft.Padding.symmetric(horizontal=16, vertical=12),
        content=ft.Row(
            spacing=10,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Icon(icon=ft.Icons.LOCAL_HOSPITAL_OUTLINED, color=ft.Colors.WHITE, size=28),
                ft.Column(
                    spacing=0,
                    expand=True,
                    controls=[
                        ft.Text("MedMate", color=ft.Colors.WHITE, size=22, weight=ft.FontWeight.BOLD),
                        ft.Text(
                            "Lab report & medicine organiser",
                            color=ft.Colors.TEAL_100,
                            size=13,
                        ),
                    ],
                ),
            ],
        ),
    )

    tabs = ft.Tabs(
        length=2,
        selected_index=0,
        expand=True,
        content=ft.Column(
            expand=True,
            spacing=0,
            controls=[
                ft.Container(
                    bgcolor=ft.Colors.WHITE,
                    content=ft.TabBar(
                        indicator_color=ft.Colors.TEAL_700,
                        label_color=ft.Colors.TEAL_800,
                        unselected_label_color=ft.Colors.BLUE_GREY_600,
                        tabs=[
                            ft.Tab(label="My report", icon=ft.Icons.DESCRIPTION_OUTLINED),
                            ft.Tab(label="My medicines", icon=ft.Icons.MEDICATION_OUTLINED),
                        ],
                    ),
                ),
                ft.TabBarView(
                    expand=True,
                    controls=[report_tab_view, meds_tab_view],
                ),
            ],
        ),
    )

    render_schedule()

    page.add(
        ft.SafeArea(
            expand=True,
            content=ft.Column(
                expand=True,
                spacing=0,
                controls=[
                    header,
                    _disclaimer_banner(),
                    tabs,
                ],
            ),
        )
    )


if __name__ == "__main__":
    ft.run(main)
