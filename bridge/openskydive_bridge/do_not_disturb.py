"""Turn GNOME's Do Not Disturb on and off."""

import shutil
import subprocess
from collections.abc import Callable, Mapping
from functools import partial

from .app_switch import Resolver, Switch
from .computer_appearance import _settings
from .computer_media import confirmed

_BANNERS = ("org.gnome.desktop.notifications", "show-banners")  # the switch in GNOME's own menu sets this
_SHOWN = {"dnd_on": "false", "dnd_off": "true"}


def _show(banners: str, allowed: Callable[[], bool]) -> bool:
    if not allowed():
        return False
    _settings("set", *_BANNERS, banners)
    return _settings("get", *_BANNERS) == banners


def _gnome(key: str) -> Switch | None:
    try:
        writable = _settings("writable", *_BANNERS) == "true"
    except (OSError, subprocess.SubprocessError):
        return None
    return partial(confirmed, partial(_show, _SHOWN[key])) if writable else None


def for_platform(platform: str, env: Mapping[str, str]) -> dict[str, Resolver]:
    gnome = platform == "linux" and "GNOME" in env.get("XDG_CURRENT_DESKTOP", "").upper().split(":")
    return dict.fromkeys(_SHOWN, _gnome) if gnome and shutil.which("gsettings") else {}
