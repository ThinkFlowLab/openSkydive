"""Where a guide step points on screen, worked out from the agent's own screenshot."""

import base64
import ctypes
import os
import struct
import sys
import zlib

import pytest

from openskydive_bridge.pointer import RULERS, Pointer, desktop_bounds, display_boxes, image_size, point_in, png_size, screen_size


def png(width: int, height: int) -> str:
    """The start of a PNG of this size, base64 as the agent sends it; only the header is read."""
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    chunk = struct.pack(">I", len(header)) + b"IHDR" + header + struct.pack(">I", zlib.crc32(b"IHDR" + header))
    return base64.b64encode(b"\x89PNG\r\n\x1a\n" + chunk + b"\x00" * 30).decode()


def screenshot(width: int, height: int) -> dict:
    return {"content": [{"type": "text", "text": "ok"}, {"type": "image", "data": png(width, height), "mimeType": "image/png"}]}


def test_a_point_is_read_from_the_code():
    assert point_in("computer.click(at=computer.point((913, 1080)))") == (913, 1080)
    assert point_in("p = computer.point((12.5, 40))\ncomputer.click(target=p)") == (12.5, 40)


def test_a_point_held_in_variables_cannot_be_read():
    assert point_in("p = computer.point((x, y))") is None
    assert point_in("app.element(3).click()") is None


def test_a_point_too_large_to_be_a_number_cannot_be_read():
    assert point_in("computer.point((" + "9" * 400 + ", 0))") is None


def test_the_size_of_a_png_is_read_from_its_header():
    assert png_size(png(1980, 1114)) == (1980, 1114)
    assert png_size("not an image") is None


def test_the_screenshot_is_found_inside_a_result():
    assert image_size(screenshot(1980, 1114)) == (1980, 1114)
    assert image_size({"content": [{"type": "text", "text": "no image"}]}) is None


# The desktop picture the agent gets has coordinate rulers along its right (64 px) and bottom (38 px).
# Measured on a real run: (913, 1079) in a 2046x1153 picture is the Chrome icon at (1179, 1394) on screen.
def test_a_point_in_the_screenshot_is_scaled_to_the_screen_without_its_rulers():
    pointer = Pointer(screen=(2560, 1440))
    pointer.saw("computer.read(view='image')", screenshot(2046, 1153))
    x, y = pointer.place("p = computer.point((913, 1079))\np.preview()")
    assert (round(x), round(y)) == (1179, 1394)


def test_only_a_desktop_screenshot_sets_the_scale():
    pointer = Pointer(screen=(2560, 1440))
    pointer.saw("app.read(view='image')", screenshot(800, 600))
    assert pointer.place("computer.click(at=computer.point((10, 10)))") is None


def test_no_place_without_a_screenshot_or_a_screen():
    assert Pointer(screen=(2560, 1440)).place("computer.click(at=computer.point((1, 1)))") is None
    blind = Pointer(screen=None)
    blind.saw("computer.read()", screenshot(1980, 1114))
    assert blind.place("computer.click(at=computer.point((1, 1)))") is None


def desktop_capture(width: int, height: int, scope: str = "desktop") -> dict:
    block = {"type": "image", "data": png(width, height), "mimeType": "image/png"}
    block["_meta"] = {"computer-use": {"imageId": "r1.1", "observationScope": scope}}
    return {"content": [{"type": "text", "text": "Image r1.1"}, block], "isError": False}


def test_a_capture_marked_as_the_desktop_sets_the_scale_whatever_the_code():
    pointer = Pointer(screen=(2560, 1440))
    pointer.saw("obs = look_around()", desktop_capture(1280 + 64, 720 + 38))
    assert pointer.place("computer.click(at=computer.point((640, 360)))") == (1280, 720)


def test_a_capture_of_one_window_does_not_set_the_scale():
    pointer = Pointer(screen=(2560, 1440))
    pointer.saw("computer.read()", desktop_capture(800, 600, scope="9f2c"))
    assert pointer.place("computer.click(at=computer.point((10, 10)))") is None


def described(width: int, height: int, display: str) -> dict:
    """A desktop read as the SDK returns it: its text says where the screen sits in the picture."""
    text = f"Desktop: full view\nScreenshot: desktop {width}x{height} px\nDisplays (x,y,width,height in desktop PNG):\n  {display} captured\n"
    capture = desktop_capture(width, height)
    capture["content"].insert(0, {"type": "text", "text": text})
    return capture


def test_the_screen_is_placed_where_the_sdk_says_it_is_in_the_picture():
    pointer = Pointer(screen=(2560, 1440))
    pointer.saw("obs = computer.read()", described(2046, 1153, '"Display 1" (0, 0, 1982, 1115)'))
    x, y = pointer.place("p = computer.point((913, 1079))")
    assert (round(x), round(y)) == (1179, 1394)


def test_a_screen_offset_in_the_picture_is_taken_off():
    pointer = Pointer(screen=(2560, 1440))
    pointer.saw("obs = computer.read()", described(1400, 900, '"Display 1" (100, 50, 1280, 720)'))
    assert pointer.place("computer.click(at=computer.point((740, 410)))") == (1280, 720)


def test_a_screen_described_with_numbers_too_large_is_not_used():
    pointer = Pointer(screen=(2560, 1440))
    huge = "9" * 400
    pointer.saw("obs = computer.read()", described(1400, 900, f'"Display 1" ({huge}, 0, 1280, 720)'))
    x, y = pointer.place("computer.point((740, 410))")
    assert all(abs(n) < 10_000 for n in (x, y))


def test_a_point_that_scales_past_any_number_is_not_placed():
    pointer = Pointer(screen=(2560, 1440))
    pointer.saw("obs = computer.read()", described(1400, 900, '"Display 1" (0, 0, 1280, 720)'))
    assert pointer.place("computer.point((" + "9" * 308 + ", 0))") is None


@pytest.mark.parametrize("box", ["(0, 0, 0, 720)", "(0, 0, 1280, 0)"])
def test_a_screen_described_with_no_width_or_height_is_not_used(box):
    picture = (0.0, 0.0, float(1400 - RULERS[0]), float(900 - RULERS[1]))
    assert display_boxes("obs = computer.read()", described(1400, 900, f'"Display 1" {box}')) == [picture]


def test_a_screen_one_pixel_wide_and_high_is_used():
    assert display_boxes("obs = computer.read()", described(1400, 900, '"Display 1" (5, 6, 1, 1)')) == [(5, 6, 1, 1)]


def test_a_point_moved_with_at_is_read_at_its_new_place():
    assert point_in("p = computer.point((913, 1079))\np = p.at((940, 1080))\np.preview()") == (940, 1080)


ON_LINUX = sys.platform.startswith("linux")


@pytest.mark.skipif(not ON_LINUX or not os.environ.get("DISPLAY"), reason="needs an X display")
def test_on_x11_the_screen_size_is_read_from_the_display():
    size = screen_size()
    assert size is not None and size[0] > 0 and size[1] > 0


class _Call:
    """A stand-in for a ctypes function: it takes restype and argtypes and returns a fixed value."""

    def __init__(self, value: object):
        self.value = value
        self.calls: list[tuple[object, ...]] = []

    def __call__(self, *args: object) -> object:
        self.calls.append(args)
        return self.value


class _FakeX11:
    def __init__(self, display: int | None, size: tuple[int, int]):
        self.XOpenDisplay = _Call(display)
        self.XDefaultScreen = _Call(0)
        self.XDisplayWidth = _Call(size[0])
        self.XDisplayHeight = _Call(size[1])
        self.XCloseDisplay = _Call(0)


def _on_linux_with(monkeypatch: pytest.MonkeyPatch, x11: _FakeX11) -> None:
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(ctypes, "CDLL", lambda name: x11)


def test_on_linux_the_screen_size_is_the_x_screen_and_the_display_is_closed(monkeypatch):
    x11 = _FakeX11(display=7, size=(1920, 1080))
    _on_linux_with(monkeypatch, x11)
    assert screen_size() == (1920.0, 1080.0)
    assert x11.XCloseDisplay.calls == [(7,)]


def test_on_linux_without_an_x_display_there_is_no_screen_size(monkeypatch):
    x11 = _FakeX11(display=None, size=(1920, 1080))
    _on_linux_with(monkeypatch, x11)
    assert screen_size() is None
    assert x11.XDefaultScreen.calls == []


# Two displays: how each driver names them (os_adapter/*/Capture), where they are, and the point of the main one.
WINDOWS = (r'"\\\\.\\DISPLAY1"', r'"\\\\.\\DISPLAY2"')
MACOS = ('"Display 1"', '"Display 2"')
RIGHT = (0.0, 0.0, 3840.0, 1080.0)  # the other display is to the right of the main one
LEFT = (-1920.0, 0.0, 3840.0, 1080.0)
ABOVE = (0.0, -1080.0, 1920.0, 2160.0)


def two_displays(names, first, second, picture=(3840, 1080)) -> dict:
    lines = f"{names[0]} {first} captured\n  {names[1]} {second} captured\nOn-screen windows:\n  \"Mail\" — \"Inbox\" (5, 6, 70, 80)"
    return described(picture[0] + RULERS[0], picture[1] + RULERS[1], lines)


@pytest.mark.parametrize("names", [WINDOWS, MACOS, MACOS[::-1]])
@pytest.mark.parametrize(("bounds", "first", "second", "picture", "point", "other"), [
    (RIGHT, "(0, 0, 1920, 1080)", "(1920, 0, 1920, 1080)", (3840, 1080), (960, 540), (2880, 540)),
    (LEFT, "(1920, 0, 1920, 1080)", "(0, 0, 1920, 1080)", (3840, 1080), (2880, 540), (960, 540)),
    (LEFT, "(0, 0, 1920, 1080)", "(1920, 0, 1920, 1080)", (3840, 1080), (2880, 540), (960, 540)),  # listed the other way
    (LEFT, "(960, 0, 960, 540)", "(0, 0, 960, 540)", (1920, 540), (1440, 270), (480, 270)),  # a picture at half size
    ((-300.0, -1000.0, 1920.0, 2080.0), "(0, 0, 1000, 1000)", "(300, 1000, 1620, 1080)", (1920, 2080), (1110, 1540),
     (500, 500)),  # above and a little to the left
    (ABOVE, "(0, 0, 1920, 1080)", "(0, 1080, 1920, 1080)", (1920, 2160), (960, 1620), (960, 540)),
])
def test_a_spot_on_the_main_one_of_two_displays_is_placed_and_one_on_the_other_is_not(
        names, bounds, first, second, picture, point, other):
    pointer = Pointer(screen=(1920, 1080), desktop=lambda: bounds)
    pointer.saw("obs = computer.read()", two_displays(names, first, second, picture))
    main, elsewhere = (f"computer.click(at=computer.point({at}))" for at in (point, other))
    assert pointer.place(main) == (960, 540) and not pointer.on_another_screen(main)
    assert pointer.place(elsewhere) is None and pointer.on_another_screen(elsewhere)


@pytest.mark.parametrize("down", [False, True])
def test_the_main_display_between_two_others_is_found(down):
    boxes = [(0, n * 1080, 1920, 1080) if down else (n * 1920, 0, 1920, 1080) for n in range(3)]
    bounds = (0.0, -1080.0, 1920.0, 3240.0) if down else (-1920.0, 0.0, 5760.0, 1080.0)
    text = "\n  ".join(f'"Display {n}" {box} captured' for n, box in enumerate(boxes))
    read = described(round(bounds[2]) + RULERS[0], round(bounds[3]) + RULERS[1], text)
    assert display_boxes("obs = computer.read()", read, bounds)[0] == boxes[1]


def test_a_screen_connected_or_moved_after_the_start_counts_from_the_next_desktop_picture():
    now = [(0.0, 0.0, 1920.0, 1080.0)]
    asked = []
    pointer = Pointer(screen=(1920, 1080), desktop=lambda: asked.append(now[0]) or now[0])
    middle, elsewhere = (f"computer.click(at=computer.point({at}))" for at in ((960, 540), (2880, 540)))
    read = "obs = computer.read()"
    pointer.saw(read, described(1920 + RULERS[0], 1080 + RULERS[1], '"Display 1" (0, 0, 1920, 1080)'))
    assert pointer.place(middle) == (960, 540)
    for bounds, main, other in ((LEFT, elsewhere, middle), (RIGHT, middle, elsewhere)):
        now[0] = bounds
        pointer.saw(read, two_displays(MACOS, "(0, 0, 1920, 1080)", "(1920, 0, 1920, 1080)"))
        assert pointer.place(main) == (960, 540) and pointer.on_another_screen(other) and pointer.place(other) is None
    pointer.saw("app.read()", {"content": []})  # no desktop picture: the displays stay, and the system is not asked
    assert pointer.place(middle) == (960, 540) and len(asked) == 3


def test_the_edges_of_a_display_belong_to_it_and_a_gap_between_two_to_none():
    pointer = Pointer(screen=(1920, 1080), desktop=lambda: RIGHT)
    pointer.saw("obs = computer.read()", two_displays(WINDOWS, "(0, 0, 1920, 1080)", "(2000, 100, 1840, 900)"))
    assert [pointer.on_another_screen(f"computer.point({at})") for at in (
        (1919, 1079), (1920, 500), (2000, 100), (3839, 999), (3840, 500), (2000, 99), (2000, 1000))] == [
        False, False, True, True, False, False, False]
    assert not pointer.on_another_screen("app.element(3).click()")


def test_a_window_s_line_is_not_a_display():
    boxes = display_boxes("obs = computer.read()", two_displays(WINDOWS, "(0, 0, 1920, 1080)", "(1920, 0, 1920, 1080)"), RIGHT)
    assert boxes == [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)]


class _FakeGraphics:
    """CoreGraphics with these displays."""

    def __init__(self, boxes, error=0):
        self.boxes, self.error = boxes, error
        self.CGDisplayBounds = _Bounds(boxes)

    def CGGetActiveDisplayList(self, most, ids, count):
        for n in range(len(self.boxes)):
            ids[n] = n
        count._obj.value = len(self.boxes)
        return self.error


class _Bounds:
    def __init__(self, boxes):
        self.boxes = boxes

    def __call__(self, number):
        x, y, w, h = self.boxes[number]
        return type("Rect", (), {"x": x, "y": y, "w": w, "h": h})


@pytest.mark.parametrize(("boxes", "error", "bounds"), [
    ([(0, 0, 1512, 982)], 0, (0, 0, 1512, 982)),
    ([(0, 0, 1512, 982), (-1920, -98, 1920, 1080)], 0, (-1920, -98, 3432, 1080)),
    ([(0, 0, 1512, 982), (1512, 0, 2560, 1440)], 0, (0, 0, 4072, 1440)),
    ([], 0, None), ([(0, 0, 1512, 982)], 1, None),
])
def test_on_macos_the_desktop_is_every_display_together(monkeypatch, boxes, error, bounds):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(ctypes, "CDLL", lambda name: _FakeGraphics(boxes, error))
    assert desktop_bounds() == bounds


@pytest.mark.parametrize(("metrics", "bounds"), [
    ({76: -1920, 77: 0, 78: 3840, 79: 1080}, (-1920, 0, 3840, 1080)), ({76: 0, 77: 0, 78: 0, 79: 0}, None),
    ({76: 0, 77: 0, 78: 1920, 79: 0}, None), ({76: 0, 77: 0, 78: 0, 79: 1080}, None),
])
def test_on_windows_the_desktop_is_the_virtual_screen(monkeypatch, metrics, bounds):
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(ctypes, "WinDLL", lambda name: type("User32", (), {"GetSystemMetrics": staticmethod(lambda key: metrics.get(key))}), raising=False)
    assert desktop_bounds() == bounds


def test_the_desktop_is_unknown_where_the_system_does_not_say(monkeypatch):
    def missing(name):
        raise OSError(name)

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(ctypes, "CDLL", missing)
    assert desktop_bounds() is None
    monkeypatch.setattr(sys, "platform", "linux")
    assert desktop_bounds() is None
