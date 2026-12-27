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
