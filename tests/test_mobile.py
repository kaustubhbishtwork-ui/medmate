"""Exercise the actual Flet button callbacks with mocked platform services."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import main


def descendants(node):
    yield node
    for attr in ("content", "controls"):
        children = getattr(node, attr, None)
        for child in children if isinstance(children, list) else [children]:
            if isinstance(child, main.ft.Control):
                yield from descendants(child)


def test_mobile_capture_and_upload(monkeypatch):
    page = MagicMock(platform=main.ft.PagePlatform.ANDROID)
    main.main(page)
    root = page.add.call_args.args[0]
    def button(label):
        return next(c for c in descendants(root) if getattr(c, "content", None) == label)

    permission = AsyncMock(return_value=main.ph.PermissionStatus.GRANTED)
    monkeypatch.setattr(main.ph.PermissionHandler, "request", permission)
    rear = MagicMock(lens_direction=main.fc.CameraLensDirection.BACK)
    monkeypatch.setattr(main.fc.Camera, "get_available_cameras", AsyncMock(return_value=[rear]))
    initialize = AsyncMock()
    monkeypatch.setattr(main.fc.Camera, "initialize", initialize)
    monkeypatch.setattr(main.fc.Camera, "take_picture", AsyncMock(return_value=b"jpeg"))

    def open_dialog(dialog):
        dialog.open = True
        asyncio.create_task(dialog.actions[1].on_click(None))

    page.show_dialog.side_effect = open_dialog
    asyncio.run(asyncio.wait_for(button("Take photo").on_click(None), 2))
    permission.assert_awaited_once_with(main.ph.Permission.CAMERA)
    initialize.assert_awaited_once_with(rear, main.fc.ResolutionPreset.VERY_HIGH, enable_audio=False)
    page.pop_dialog.assert_called_once()
    assert any(isinstance(c, main.ft.Image) and c.src == b"jpeg" for c in descendants(root))

    picker = AsyncMock(return_value=[main.ft.FilePickerFile(1, "upload.png", 3, bytes=b"png")])
    monkeypatch.setattr(main.ft.FilePicker, "pick_files", picker)
    asyncio.run(button("Upload report").on_click(None))
    picker.assert_awaited_once_with(with_data=True)
    assert any(isinstance(c, main.ft.Image) and c.src == b"png" for c in descendants(root))


def test_medicine_workspace_review_edit_and_clear():
    page = MagicMock()
    main.main(page)
    root = page.add.call_args.args[0]
    tabs = next(c for c in descendants(root) if isinstance(c, main.ft.TabBarView))
    medicines = tabs.controls[1]

    def find(attr, value):
        return next(c for c in descendants(medicines) if getattr(c, attr, None) == value)

    export = find("content", "Export calendar (.ics)")
    assert export.disabled
    find("content", "Load sample").on_click(None)
    check = find("label", "I have checked this against the prescription")
    check.value = True
    check.on_change(MagicMock(control=check))
    assert not export.disabled
    dose = find("label", "Dose")
    dose.value = "edited"
    dose.on_change(MagicMock(control=dose))
    assert not check.value and export.disabled
    find("content", "Clear").on_click(None)
    assert not find("label", "One medicine per line").value


def test_privacy_notice_and_illustrations():
    from xml.etree import ElementTree

    page = MagicMock()
    main.main(page)
    root = page.add.call_args.args[0]
    images = [c for c in descendants(root) if isinstance(c, main.ft.Image)]
    assert len(images) == 2
    for image in images:
        assert ElementTree.fromstring(image.src).tag.endswith("svg")
    privacy = next(c for c in descendants(root) if isinstance(c, main.ft.IconButton)
                   and c.tooltip == "Privacy and safety")
    privacy.on_click(None)
    notice = page.show_dialog.call_args.args[0]
    assert "Render" in notice.content.value and "Gemini" in notice.content.value
    notice.actions[0].on_click(None)
    page.pop_dialog.assert_called_once()


def test_phone_tabs_share_width_and_inputs_grow_with_content():
    page = MagicMock()
    main.main(page)
    controls = list(descendants(page.add.call_args.args[0]))
    bar = next(c for c in controls if isinstance(c, main.ft.TabBar))
    assert not bar.scrollable
    assert bar.tab_alignment == main.ft.TabAlignment.FILL
    fields = [c for c in controls if isinstance(c, main.ft.TextField) and c.multiline]
    assert len(fields) == 2
    assert all(f.min_lines == 2 and f.max_lines >= 10 for f in fields)
