"""Checks the installed app on a GitHub runner using its bundled Python from the installed bridge folder."""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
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


def escape_pair() -> None:
    command = {
        "linux": ["xdotool", "key", "--repeat", "2", "--delay", "100", "Escape"],
        "darwin": ["osascript", "-e", 'tell application "System Events" to key code 53',
                   "-e", "delay 0.1", "-e", 'tell application "System Events" to key code 53'],
        "win32": ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                  "Add-Type -AssemblyName System.Windows.Forms; [Windows.Forms.SendKeys]::SendWait('{ESC}{ESC}')"],
    }
    subprocess.run(command[sys.platform], check=True, timeout=10)


async def stop(remote: RemoteControl, page: DryPage) -> None:
    async with asyncio.timeout(90):
        while True:
            if (await remote.task_status())["phase"] != "working":
                raise RuntimeError("The second task must be working before double Escape")
            if page.ops:
                break
            await asyncio.sleep(.05)
    count = len(page.ops)
    escape_pair()
    async with asyncio.timeout(STOP_LIMIT):
        while (await remote.task_status())["phase"] != "stopped":
            await asyncio.sleep(.05)
    await asyncio.sleep(QUIET)
    if len(page.ops) != count or (await remote.task_status())["phase"] != "stopped":
        raise RuntimeError("Late form input or task restart after double Escape")
    print(f"Double Escape stopped the task. No form input followed for {QUIET} seconds.")


async def exercise(link: Path, home: Path) -> None:
    remote = RemoteControl(lambda: AppLink.open(read_endpoint(link)), accept_timeout=30, wait_timeout=180)
    try:
        await calculator(remote)
        _, page, chrome = bridge_task.prepare("form", home)
        try:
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


def main() -> None:
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("Run only on a GitHub-hosted desktop")
    key = os.environ.pop("OPENROUTER_API_KEY")
    if not key:
        raise SystemExit("Missing OpenRouter key")
    if sys.platform != "darwin":
        demo_platform.install_calc(bridge_task)
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        before, _, _ = bridge_task.prepare("calc", home)
        if not before["reset_ok"]:
            raise RuntimeError("Calculator did not reset")
        run([sys.argv[1]], home, key)


if __name__ == "__main__":
    main()
