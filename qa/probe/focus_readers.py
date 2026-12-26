"""Which control has the keyboard, asked of the system itself: role words and milliseconds. For scroll_probe.py."""

import ctypes
import subprocess
import sys
import time

LINUX = r'''
import sys, time, gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi
began = time.perf_counter()
seen, found = 0, "nothing focused"
desktop = Atspi.get_desktop(0)
stack = [desktop.get_child_at_index(i) for i in range(desktop.get_child_count())]
names = [a.get_name() for a in stack if a]
stack = [a for a in stack if a and "hrom" in (a.get_name() or "")]
while stack and seen < 4000:
    node = stack.pop(); seen += 1
    try:
        if node.get_state_set().contains(Atspi.StateType.FOCUSED):
            found = node.get_role_name() + " of " + str(node.get_attributes().get("tag"))
            if node.get_role_name() not in ("frame", "document web"): break
        stack += [c for c in (node.get_child_at_index(i) for i in range(min(node.get_child_count(), 200))) if c]
    except Exception as error:
        found = repr(error)
print(found, "| nodes", seen, "| ms", round((time.perf_counter() - began) * 1000, 1), "| apps", names)
'''


def _linux() -> str:
    done = subprocess.run(["/usr/bin/python3", "-c", LINUX], capture_output=True, text=True, timeout=30)
    return (done.stdout or done.stderr[-300:]).strip()


class _Guid(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]


_uia = None


def _method(pointer, index, *types):
    table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *types)(table[index])


def _windows() -> str:
    global _uia
    ole = ctypes.OleDLL("ole32")
    if _uia is None:
        try:
            ole.CoInitializeEx(None, 0)
        except OSError:
            pass  # another part of this thread chose its kind already
        kind, face = _Guid(), _Guid()
        ole.CLSIDFromString(ctypes.c_wchar_p("{ff48dba4-60ef-4201-aa87-54103eef594e}"), ctypes.byref(kind))
        ole.CLSIDFromString(ctypes.c_wchar_p("{30cbe57d-d9d0-452a-ab13-7ac5ac4825ee}"), ctypes.byref(face))
        _uia = ctypes.c_void_p()
        ole.CoCreateInstance(ctypes.byref(kind), None, 1, ctypes.byref(face), ctypes.byref(_uia))
    element, number, name = ctypes.c_void_p(), ctypes.c_int(), ctypes.c_wchar_p()
    result = _method(_uia, 8, ctypes.POINTER(ctypes.c_void_p))(_uia, ctypes.byref(element))
    if result or not element:
        return f"GetFocusedElement gave {result:#x}"
    _method(element, 21, ctypes.POINTER(ctypes.c_int))(element, ctypes.byref(number))
    _method(element, 23, ctypes.POINTER(ctypes.c_wchar_p))(element, ctypes.byref(name))
    _method(element, 2)(element)
    return f"control type {number.value} {name.value!r}"


def _macos(pid: int) -> str:
    ax = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    pointer = ctypes.c_void_p
    ax.AXUIElementCreateApplication.restype, ax.AXUIElementCreateApplication.argtypes = pointer, [ctypes.c_int]
    ax.AXUIElementCopyAttributeValue.argtypes = [pointer, pointer, ctypes.POINTER(pointer)]
    ax.AXUIElementSetMessagingTimeout.argtypes = [pointer, ctypes.c_float]
    cf.CFStringCreateWithCString.restype, cf.CFStringCreateWithCString.argtypes = pointer, [pointer, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringGetCString.argtypes = [pointer, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]

    def ask(element, name: str):
        found = pointer()
        error = ax.AXUIElementCopyAttributeValue(element, cf.CFStringCreateWithCString(None, name.encode(), 0x08000100), ctypes.byref(found))
        return error, found

    app = ax.AXUIElementCreateApplication(pid)
    ax.AXUIElementSetMessagingTimeout(app, 2.0)
    error, focused = ask(app, "AXFocusedUIElement")
    if error:
        return f"AXFocusedUIElement gave {error}"
    words = []
    for name in ("AXRole", "AXSubrole"):
        error, value = ask(focused, name)
        text = ctypes.create_string_buffer(200)
        if not error and cf.CFStringGetCString(value, text, 200, 0x08000100):
            words.append(text.value.decode())
    return " ".join(words)


def focused(pid: int) -> str:
    began = time.perf_counter()
    try:
        match sys.platform:
            case "win32":
                said = _windows()
            case "darwin":
                said = _macos(pid)
            case _:
                said = _linux()
    except Exception as error:  # noqa: BLE001 - a probe writes down what went wrong
        said = repr(error)
    return f"{said} [{(time.perf_counter() - began) * 1000:.1f} ms]"


def switch_on(pid: int) -> str:
    """Tells a macOS Chrome that somebody reads its page, as the driver does before it reads a tree."""
    ax = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
    cf = ctypes.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
    pointer = ctypes.c_void_p
    ax.AXUIElementCreateApplication.restype, ax.AXUIElementCreateApplication.argtypes = pointer, [ctypes.c_int]
    ax.AXUIElementSetAttributeValue.argtypes = [pointer, pointer, pointer]
    cf.CFStringCreateWithCString.restype, cf.CFStringCreateWithCString.argtypes = pointer, [pointer, ctypes.c_char_p, ctypes.c_uint32]
    name = cf.CFStringCreateWithCString(None, b"AXManualAccessibility", 0x08000100)
    return str(ax.AXUIElementSetAttributeValue(ax.AXUIElementCreateApplication(pid), name, pointer.in_dll(cf, "kCFBooleanTrue")))


def pointer_at() -> tuple[int, int]:
    match sys.platform:
        case "win32":
            at = (ctypes.c_long * 2)()
            ctypes.windll.user32.GetCursorPos(ctypes.byref(at))
            return at[0], at[1]
        case "darwin":
            class Point(ctypes.Structure):
                _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]
            cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            cg.CGEventCreate.restype, cg.CGEventCreate.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
            cg.CGEventGetLocation.restype, cg.CGEventGetLocation.argtypes = Point, [ctypes.c_void_p]
            spot = cg.CGEventGetLocation(cg.CGEventCreate(None))
            return round(spot.x), round(spot.y)
        case _:
            x11 = ctypes.CDLL("libX11.so.6")
            x11.XOpenDisplay.restype = ctypes.c_void_p
            x11.XDefaultRootWindow.restype, x11.XDefaultRootWindow.argtypes = ctypes.c_ulong, [ctypes.c_void_p]
            display = ctypes.c_void_p(x11.XOpenDisplay(None))
            ids, numbers, mask = (ctypes.c_ulong * 2)(), (ctypes.c_int * 4)(), ctypes.c_uint()
            x11.XQueryPointer(display, ctypes.c_ulong(x11.XDefaultRootWindow(display)), ctypes.byref(ids, 0), ctypes.byref(ids, 8),
                              *(ctypes.byref(numbers, 4 * i) for i in range(4)), ctypes.byref(mask))
            x11.XCloseDisplay(display)
            return numbers[0], numbers[1]
