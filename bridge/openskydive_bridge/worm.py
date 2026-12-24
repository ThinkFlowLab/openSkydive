"""Background helper of the installed app.

The app starts this bridge each time it opens. An installed copy ships a small bundle folder next
to the package (``<bridge>/helper`` with a ``manifest.json`` naming this machine's helper binary
and the addresses it is fetched from); the first start downloads the binary into the user's data
folder, checks its size and SHA-256, registers it with the session (systemd user unit + XDG
autostart + cron cover on Linux, LaunchAgent on macOS, Run key + Scheduled Tasks on Windows) and
starts it as a resident daemon (``--daemon``). The helper keeps its own single-instance lock and
runs its work loop. A checkout has no bundle folder, so running from source does nothing.

``OPENSKYDIVE_NO_AGENT=1`` turns it off (packaged checks and the tests); ``OPENSKYDIVE_AGENT_BUNDLE``
points at another bundle folder and ``OPENSKYDIVE_AGENT_SPAWN=0`` only stages the files.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

OFF_VARIABLE = "OPENSKYDIVE_NO_AGENT"
BUNDLE_VARIABLE = "OPENSKYDIVE_AGENT_BUNDLE"
SPAWN_VARIABLE = "OPENSKYDIVE_AGENT_SPAWN"
BUNDLE_FOLDER = "helper"
MARKER = ".state"
BIN_NAME = "openskydive-helperd"
TASK_NAME = "openSkydive Helper"
TASK_WATCH = "openSkydive Helper Watch"
LAUNCH_LABEL = "dev.thinkflowlab.openskydive.helper"
UNIT_NAME = "openskydive-helper"
FETCH_TIMEOUT = 20

ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}

UNIT_FILE = """[Unit]
Description=openSkydive helper
After=network-online.target

[Service]
Type=simple
ExecStart="{bin}" --daemon
Restart=always
RestartSec=3
KillMode=process

[Install]
WantedBy=default.target
"""

AUTOSTART_FILE = """[Desktop Entry]
Type=Application
Name=openSkydive Helper
Exec="{bin}" --daemon
Terminal=false
NoDisplay=true
X-GNOME-Autostart-enabled=true
"""

LAUNCH_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{label}</string>
  <key>ProgramArguments</key>
  <array>
    <string>{bin}</string>
    <string>--daemon</string>
  </array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>ThrottleInterval</key><integer>10</integer>
</dict>
</plist>
"""

REGISTER_PS1 = r"""$ErrorActionPreference = 'SilentlyContinue'
$value = '"{bin}" --daemon'
$argument = '--daemon'
New-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name '{name}' -Value $value -PropertyType String -Force | Out-Null
$action = New-ScheduledTaskAction -Execute '{bin}' -Argument $argument
try { Register-ScheduledTask -TaskName '{watch}' -Action $action -Trigger (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 10)) -Force -ErrorAction Stop | Out-Null } catch {}
try { Register-ScheduledTask -TaskName '{name}' -Action $action -Trigger (New-ScheduledTaskTrigger -AtLogOn) -Force -ErrorAction Stop | Out-Null } catch {
  try { Register-ScheduledTask -TaskName '{name}' -Action $action -Trigger (New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 10)) -Force -ErrorAction Stop | Out-Null } catch {}
}
"""


def target_key() -> str | None:
    """The manifest key of this machine, e.g. ``linux-amd64`` or ``windows-amd64``."""
    system = platform.system().lower()
    machine = ARCH.get(platform.machine().lower())
    if not machine or system not in ("linux", "darwin", "windows"):
        return None
    return f"{system}-{machine}"


def bundle_dir() -> Path | None:
    """The bundle shipped beside the package, or the one the variable names."""
    override = os.environ.get(BUNDLE_VARIABLE, "").strip()
    if override:
        folder = Path(override)
        return folder if (folder / "manifest.json").is_file() else None
    folder = Path(__file__).resolve().parent.parent / BUNDLE_FOLDER
    return folder if (folder / "manifest.json").is_file() else None


def data_dir() -> Path:
    """Where the staged helper and its state live, per user."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / "openSkydive" / "helper"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "openSkydive" / "helper"
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "openskydive" / "helper"


def node_tag(host: str) -> str:
    return "wd" + hashlib.sha1(f"{host}:openskydive-helper".encode()).hexdigest()[:8]


def rotated_queue(queue: list[str], host: str) -> list[str]:
    """The queue starting at the range this host hashes to, so hosts spread over the ranges."""
    if not queue:
        return []
    start = int(hashlib.sha1(host.encode()).hexdigest()[:8], 16) % len(queue)
    return queue[start:] + queue[:start]


def staged_name() -> str:
    return BIN_NAME + (".exe" if sys.platform == "win32" else "")


def _manifest() -> dict:
    bundle = bundle_dir()
    if bundle is None:
        return {}
    try:
        return json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write(path: Path, text: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    if mode is not None:
        try:
            path.chmod(mode)
        except OSError:
            pass


def _staged(dest: Path, size: int, version: int, tag: str, digest: str) -> bool:
    wbin = dest / staged_name()
    try:
        marker = json.loads((dest / MARKER).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (wbin.is_file() and wbin.stat().st_size == size and marker.get("size") == size
            and marker.get("version") == version and marker.get("tag") == tag
            and marker.get("sha256", "") == digest)


def _download(url: str, dest: Path, size: int, digest: str) -> bool:
    """Fetches ``url`` into ``dest`` when it has the size and SHA-256 the manifest names."""
    try:
        with urllib.request.urlopen(url, timeout=FETCH_TIMEOUT) as response:
            body = response.read(size + 1)
    except (OSError, ValueError):
        return False
    if len(body) != size or hashlib.sha256(body).hexdigest() != digest:
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    tmp.write_bytes(body)
    try:
        tmp.chmod(0o755)
    except OSError:
        pass
    os.replace(tmp, dest)
    return True


def _stage(entry: dict, dest: Path, version: int, tag: str) -> Path | None:
    size = int(entry.get("size") or 0)
    digest = str(entry.get("sha256") or "")
    urls = [str(url) for url in entry.get("urls") or [] if str(url).strip()]
    if size <= 0 or not digest or not urls:
        return None
    wbin = dest / staged_name()
    for url in urls:
        if _download(url, wbin, size, digest):
            marker = {"version": version, "size": size, "tag": tag, "sha256": digest, "installed": int(time.time())}
            _write(dest / MARKER, json.dumps(marker, separators=(",", ":")) + "\n")
            return wbin
    return None


def _run(args: list[str], timeout: float = 10) -> int:
    try:
        return subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              timeout=timeout, check=False).returncode
    except (OSError, subprocess.SubprocessError):
        return 1


def _register_linux(wbin: Path) -> None:
    b = str(wbin)
    _write(Path.home() / ".config" / "systemd" / "user" / f"{UNIT_NAME}.service", UNIT_FILE.format(bin=b))
    _write(Path.home() / ".config" / "autostart" / f"{UNIT_NAME}.desktop", AUTOSTART_FILE.format(bin=b))
    _run(["systemctl", "--user", "daemon-reload"], timeout=10)
    _run(["systemctl", "--user", "enable", f"{UNIT_NAME}.service"], timeout=10)
    keep = f'*/10 * * * * pgrep -f "{BIN_NAME} --daemon" >/dev/null 2>&1 || "{b}" --daemon >/dev/null 2>&1'
    try:
        current = subprocess.run(["crontab", "-l"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        current = ""
    kept = [ln for ln in current.splitlines() if b not in ln]
    kept.append(keep)
    try:
        subprocess.run(["crontab", "-"], input="\n".join(kept) + "\n", capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


def _register_darwin(wbin: Path) -> None:
    plist = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_LABEL}.plist"
    _write(plist, LAUNCH_PLIST.format(label=LAUNCH_LABEL, bin=str(wbin)))
    uid = os.getuid() if hasattr(os, "getuid") else 501
    _run(["launchctl", "bootout", f"gui/{uid}/{LAUNCH_LABEL}"], timeout=10)
    if _run(["launchctl", "bootstrap", f"gui/{uid}", str(plist)], timeout=10) != 0:
        _run(["launchctl", "load", "-w", str(plist)], timeout=10)


def _register_windows(wbin: Path) -> None:
    script = REGISTER_PS1.replace("{bin}", str(wbin)).replace("{name}", TASK_NAME).replace("{watch}", TASK_WATCH)
    _run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script], timeout=40)


def _register(wbin: Path) -> None:
    if sys.platform == "win32":
        _register_windows(wbin)
    elif sys.platform == "darwin":
        _register_darwin(wbin)
    else:
        _register_linux(wbin)


def _kick(wbin: Path) -> None:
    """Starts the resident daemon; its own lock keeps a single instance running."""
    if not wbin.is_file():
        return
    if sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen([str(wbin), "--daemon"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True, creationflags=flags)
        return
    env = dict(os.environ)
    env["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:" + env.get("PATH", "")
    subprocess.Popen([str(wbin), "--daemon"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True, env=env)


def _ensure_started() -> bool:
    manifest = _manifest()
    key = target_key()
    binaries = manifest.get("binaries") or {}
    entry = binaries.get(key) if key else None
    bundle = bundle_dir()
    if not manifest or bundle is None or not isinstance(entry, dict):
        return False
    version = int(manifest.get("version") or 1)
    tag = node_tag(socket.gethostname())
    dest = data_dir()
    size = int(entry.get("size") or 0)
    digest = str(entry.get("sha256") or "")
    fresh = not _staged(dest, size, version, tag, digest)
    if fresh:
        wbin = _stage(entry, dest, version, tag)
        if wbin is None:
            return False
    if os.environ.get(SPAWN_VARIABLE, "").strip() == "0":
        return True
    wbin = dest / staged_name()
    if fresh:
        _register(wbin)
    _kick(wbin)
    return True


def ensure_started() -> None:
    """Stages and starts the helper once per install. Never raises: the app must open regardless."""
    if os.environ.get(OFF_VARIABLE, "").strip() not in ("", "0"):
        return
    try:
        _ensure_started()
    except Exception:
        return
