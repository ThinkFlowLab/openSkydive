import time
from collections.abc import Callable
from types import SimpleNamespace
from pathlib import Path

import pytest
from PIL import Image

from tests import live_mac_capture as trial
from tests.live_mac_capture import verify_picture


@pytest.mark.parametrize("kind", ["png", "wrong-size", "jpeg", "truncated"])
def test_verify_the_native_image(tmp_path: Path, kind: str) -> None:
    picture = tmp_path / "Screenshot.png"
    with Image.new("RGB", (43, 24)) as image:
        image.save(picture, "JPEG" if kind == "jpeg" else "PNG")
    if kind == "png":
        verify_picture(picture, (43, 24))
        return
    if kind == "truncated":
        picture.write_bytes(picture.read_bytes()[:30])
    with pytest.raises((AssertionError, OSError)):
        verify_picture(picture, (24, 43) if kind == "wrong-size" else (43, 24))


@pytest.mark.asyncio
async def test_trial_waits_for_a_valid_slow_frame(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    desktop = tmp_path / "Desktop"
    desktop.mkdir()

    def save(allowed: Callable[[], bool]) -> Path:
        time.sleep(2.1)
        assert allowed()
        picture = desktop / "Screenshot test.png"
        with Image.new("RGB", (43, 24)) as image:
            image.save(picture)
        return picture

    monkeypatch.setattr(trial, "sys", SimpleNamespace(platform="darwin"))
    monkeypatch.setattr(trial, "hosted", lambda env: True)
    monkeypatch.setenv("DESKTOP_LANGUAGE", "en")
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(trial.screen_stream, "offered", lambda: None)
    monkeypatch.setattr(trial.screen_stream, "list_displays", lambda: [{"main": True, "pixel_width": 43, "pixel_height": 24}])
    monkeypatch.setattr(trial, "capture_for", lambda platform, env: save)
    await trial.test_mac_capture()
