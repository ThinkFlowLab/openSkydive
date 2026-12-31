"""Checks the installed app on a GitHub runner using its bundled Python from the installed bridge folder."""

import asyncio
import errno
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

QA = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(Path.cwd()), str(QA / "live"), str(QA / "demo")]

import bridge_task
import demo_platform
from form_page import DryPage
from openskydive_bridge.app_link import AppLink, read_endpoint
from openskydive_bridge.remote_control import RemoteControl

START_LIMIT = 60
STOP_LIMIT = 1.5
LATE_INPUT_MS = 200  # escape_pair() reads the clock just before the second Escape, and a key already sent still arrives
QUIET = 3


def settings(home: Path, key: str) -> dict[str, str]:
    (home / "settings.json").write_text(json.dumps({
        "mcpEnabled": True, "micOn": False, "setupSeen": True, "keepHistory": False,
        "checkUpdates": False, "lastVersion": "999.0.0",
    }))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("OPENSKYDIVE_", "PYTHON"))}
    return dict(env, OPENSKYDIVE_HOME=str(home), OPENSKYDIVE_MCP_FILE=str(home / "mcp.json"), OPENROUTER_API_KEY=key)


def display() -> str | None:
    return bridge_task.calc_display(bridge_task.calc_tree())


async def calculator(remote: RemoteControl) -> None:
    result = await remote.run_task(bridge_task.TASKS["calc"])
    if result["outcome"] != "done" or display() != bridge_task.CALC_WANT["calc"]:
        raise RuntimeError(f"Calculator failed the display or completion check ({result['outcome']})")
    print("Calculator displayed 84 and the installed agent reported done.")


class StopPage(DryPage):
    last_input = 0
    heartbeat = 0

    def document(self) -> bytes:
        return super().document() + b"""<script>
        let lastInput = 0;
        for (const kind of ["pointerdown", "click", "keydown", "input", "wheel"]) {
          document.addEventListener(kind, e => {
            if (e.key !== "Escape") lastInput = Date.now();
          }, true);
        }
        setInterval(() => fetch("/observe", {method: "POST",
          body: JSON.stringify({op: "observe", at: Date.now(), lastInput})}), 100);
        </script>"""

    def apply(self, op: dict[str, int | str]) -> None:
        if op.get("op") != "observe":
            super().apply(op)
            return
        with self._lock:
            self.last_input = max(self.last_input, int(op["lastInput"]))
            self.heartbeat = max(self.heartbeat, int(op["at"]))


def open_form(home: Path) -> tuple[StopPage, subprocess.Popen[bytes]]:
    page = StopPage()
    page.start()
    try:
        browser = subprocess.Popen([
            bridge_task.CHROME, f"--user-data-dir={home / 'form'}", f"--app={page.url}",
            "--window-size=900,900", "--no-first-run", "--no-default-browser-check", *bridge_task.FORM_FLAGS,
        ], env=bridge_task.FORM_ENV)
    except OSError:
        page.close()
        raise
    return page, browser


def escape_pair() -> int:
    # The app can consume both shortcuts before the form sees them.
    command = {
        "linux": ["bash", "-ec", "xdotool key Escape; sleep .1; date +%s%3N; exec xdotool key Escape"],
        "darwin": ["osascript", "-l", "JavaScript", "-e",
                   "const events = Application('System Events'); events.keyCode(53); delay(.1); "
                   "const stamp = Date.now(); events.keyCode(53); String(stamp)"],
        "win32": ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                  "$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Windows.Forms; "
                  "[Windows.Forms.SendKeys]::SendWait('{ESC}'); Start-Sleep -Milliseconds 100; "
                  "$stamp=[DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds(); "
                  "[Windows.Forms.SendKeys]::SendWait('{ESC}'); $stamp"],
    }
    return int(subprocess.run(command[sys.platform], check=True, timeout=10, stdout=subprocess.PIPE).stdout)


async def wait_for_form(page: StopPage, browser: subprocess.Popen[bytes]) -> None:
    async with asyncio.timeout(START_LIMIT):
        while not page.heartbeat:
            if browser.poll() is not None:
                raise RuntimeError(f"Browser exited before loading the form ({browser.returncode})")
            await asyncio.sleep(.05)


async def observed_until(page: StopPage, stamp: float) -> None:
    async with asyncio.timeout(5):
        while page.heartbeat < stamp:
            await asyncio.sleep(.05)


async def stop(remote: RemoteControl, page: StopPage) -> None:
    async with asyncio.timeout(90):
        while True:
            if (await remote.task_status())["phase"] != "working":
                raise RuntimeError("The second task must be working before double Escape")
            if page.ops:
                break
            await asyncio.sleep(.05)
    sent = escape_pair()
    remaining = STOP_LIMIT - (time.time() - sent / 1000)
    if remaining <= 0:
        raise TimeoutError("Escape sender exceeded the stop deadline")
    async with asyncio.timeout(remaining):
        while (await remote.task_status())["phase"] != "stopped":
            await asyncio.sleep(.05)
    await observed_until(page, (time.time() + QUIET) * 1000)
    late, phase = page.last_input - sent, (await remote.task_status())["phase"]
    if late > LATE_INPUT_MS or phase != "stopped":
        raise RuntimeError(f"After double Escape: last form input {late:+d} ms after it, task {phase}, "
                           f"{len(page.ops)} changes: {page.ops[-8:]}")
    print(f"Double Escape stopped the task: last form input {late:+d} ms after it, limit {LATE_INPUT_MS} ms.")


async def exercise(link: Path, home: Path) -> None:
    remote = RemoteControl(lambda: AppLink.open(read_endpoint(link)), accept_timeout=30, wait_timeout=180)
    try:
        await calculator(remote)
        page, chrome = open_form(home)
        try:
            await wait_for_form(page, chrome)
            await remote.run_task(bridge_task.TASKS["form"], wait=False)
            await stop(remote, page)
        finally:
            page.close()
            chrome.terminate()
            chrome.wait(10)
    finally:
        await remote.close()


async def check_app(app: subprocess.Popen[bytes], home: Path) -> None:
    link = home / "mcp.json"
    async with asyncio.timeout(START_LIMIT):
        while not link.exists():
            if app.poll() is not None:
                raise RuntimeError(f"Installed app exited before opening MCP ({app.returncode})")
            await asyncio.sleep(.1)
    await exercise(link, home)
    if app.poll() is not None:
        raise RuntimeError("Installed app exited during the check")


def run(command: list[str], home: Path, key: str) -> None:
    with (home / "app.log").open("wb") as log:
        app = subprocess.Popen(command, env=settings(home, key), stdout=log, stderr=subprocess.STDOUT)
        try:
            asyncio.run(check_app(app, home))
        finally:
            app.terminate()
            try:
                app.wait(10)
            except subprocess.TimeoutExpired:
                app.kill()
                app.wait()


def remove_profile(home: Path) -> None:
    """Chrome helpers may finish writing the disposable profile just after the browser exits."""
    for attempt in range(11):
        try:
            shutil.rmtree(home)
            return
        except OSError as error:
            if error.errno != errno.ENOTEMPTY or attempt == 10:
                raise
            time.sleep(0.2)


def main() -> None:
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("Run only on a GitHub-hosted desktop")
    os.environ.pop("COMPUTER_USE_MACOS_DRIVER", None)
    key = os.environ.pop("OPENROUTER_API_KEY")
    if not key:
        raise SystemExit("Missing OpenRouter key")
    if sys.platform != "darwin":
        demo_platform.install_calc(bridge_task)
    home = Path(tempfile.mkdtemp())
    try:
        before, _, _ = bridge_task.prepare("calc", home)
        if not before["reset_ok"]:
            raise RuntimeError("Calculator did not reset")
        run([sys.argv[1]], home, key)
    finally:
        remove_profile(home)


if __name__ == "__main__":
    main()
