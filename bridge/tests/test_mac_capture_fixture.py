from pathlib import Path

import pytest
from PIL import Image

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
