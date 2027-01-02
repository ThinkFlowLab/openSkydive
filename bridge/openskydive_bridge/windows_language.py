"""The language Windows is shown in, in English words ("Simplified Chinese"), for the note on how apps are named there.

It is the person's display language, which the Start menu's names are in: not the region, nor the keyboard's language.
None where it cannot be told, and on macOS and Linux.
"""

from __future__ import annotations

import re
import sys

_ENGLISH_NAME = 0x1001  # LOCALE_SENGLISHLANGUAGENAME: without the region
_NO_NUMBER = 0x1000  # every language without a number of its own has this one; asked its name, Windows gives the region's


def name() -> str | None:
    if sys.platform != "win32":
        return None
    try:
        number, shown = _read()
    except Exception:  # noqa: BLE001 - the note then stays as it is without the language
        return None
    if number in (0, _NO_NUMBER):
        return None
    script = re.fullmatch(r"([\w ]+) \(([\w ]+)\)", shown)  # Chinese (Simplified)
    shown = f"{script[2]} {script[1]}" if script else shown
    return shown if re.fullmatch(r"[^\W\d_][\w ,'()-]{0,39}", shown) else None


def _read() -> tuple[int, str]:
    """The number of the display language, and its English name."""
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32")
    number, text = kernel32.GetUserDefaultUILanguage() & 0xFFFF, ctypes.create_unicode_buffer(128)
    return number, text.value if kernel32.GetLocaleInfoW(number, _ENGLISH_NAME, text, len(text)) else ""
