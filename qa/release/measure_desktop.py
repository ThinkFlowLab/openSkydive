"""Measure an installed app and its desktop driver on an isolated GitHub runner without a model."""

import asyncio
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image, ImageChops

import installed
from computer_use import Computer
from computer_use.errors import ComputerUseError
from openskydive_bridge.remote_control import RemoteControl
from server import DemoServer

TRIALS = ((1, 0), *((seed, run) for run in (1, 2, 3) for seed in (1, 2, 3)))


def target(png: bytes) -> tuple[int, int] | None:
    image = Image.open(io.BytesIO(png)).convert("RGB")
    difference = ImageChops.difference(image, Image.new("RGB", image.size, "#2f6bff"))
    bounds = difference.convert("L").point(lambda x: 255 if x < 12 else 0).getbbox()
    if bounds is None:
        return None
    left, top, right, bottom = bounds
    return (left + right) // 2, (top + bottom) // 2


def age_bounds(frames: list[tuple[int, int]], receipts: list[int]) -> list[int]:
    if len(frames) != len(receipts):
        return []
    return [stamp - delivered for (_, delivered), stamp in zip(frames, receipts) if stamp >= delivered]


async def interrupt(remote: RemoteControl) -> float:
    task = await remote.begin("Observe the test desktop", "act")
    if task["phase"] != "working":
        raise RuntimeError("No active task")
    start = time.perf_counter()
    result = await remote.stop()
    elapsed = time.perf_counter() - start
    if result["phase"] != "stopped" or result["task"] != task["task"]:
        raise RuntimeError("No stop for the current task")
    return round(elapsed * 1000, 3)


async def stops(home: Path, app: subprocess.Popen[bytes]) -> None:
    link = home / "mcp.json"
    async with asyncio.timeout(installed.START_LIMIT):
        while not link.exists():
            if app.poll() is not None:
                raise RuntimeError("App exited before connecting")
            await asyncio.sleep(.1)
    remote = RemoteControl(lambda: installed.AppLink.open(installed.read_endpoint(link)), accept_timeout=30)
    try:
        for seed, run in TRIALS:
            emit("stop", seed, run, {"stop_ms": await interrupt(remote)})
    finally:
        await remote.close()


def emit(item: str, seed: int, run: int, result: dict[str, object]) -> None:
    print("MEASURE", json.dumps(dict(item=item, seed=seed, run=run, **result)), flush=True)


def exercise_grid(server: DemoServer, title: str, duration: int) -> dict[str, object]:
    frames = []
    with Computer() as computer:
        deadline = time.monotonic() + 60
        while not (windows := [a for a in computer.list_apps() if title in a.window_titles]):
            if time.monotonic() >= deadline:
                raise TimeoutError("Missing grid window")
            time.sleep(.2)
        window = computer.app(windows[0].id)
        window.read()
        ref = 0
        if sys.platform == "darwin":
            choices = computer.list_windows(app_name=windows[0].display_name)
            ref, = (w.window_ref for w in choices.windows if w.title == title)
        end = time.monotonic() + duration + 12
        while time.monotonic() < end and not server.result("grid").get("finished"):
            before = time.time_ns() // 1_000_000
            shot = window.read(view="image", window=ref).screenshot
            delivered = time.time_ns() // 1_000_000
            point = target(bytes(shot))
            if point:
                window.click(at=point, window=ref)
                frames.append((before, delivered))
    return grid_result(server, frames)


def grid_result(server: DemoServer, frames: list[tuple[int, int]]) -> dict[str, object]:
    page = server.result("grid")
    if not page:
        raise TimeoutError("Missing grid page result")
    clicks = [entry["t"] for entry in page["clicks"]]
    return {"finished": page["finished"], "metrics": page["metrics"], "lower_ms": age_bounds(frames, clicks)}


def shutdown(process: subprocess.Popen[bytes]) -> None:
    process.terminate()
    try:
        process.wait(10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(10)
        raise


def grid(seed: int, run: int, ttl: int) -> None:
    # The grid's minimum TTL is 0.5 page seconds. The faster clock keeps the desired real duration.
    duration, speed = (60, 1) if ttl == 4000 else (10, 5)
    title = f"Grid-{ttl}-{seed}-{run}"
    server = DemoServer().start()
    try:
        url = (f"{server.url}grid.html?title={title}&seed={seed}&timescale={speed}"
               f"&duration={duration * speed}&ttl={ttl * speed / 1000}")
        # Chrome helpers may still write after browser exit. The hosted runner removes its temp tree.
        profile = tempfile.mkdtemp(dir=os.environ.get("RUNNER_TEMP"))
        browser = subprocess.Popen([installed.bridge_task.CHROME, f"--app={url}", "--window-size=900,900",
                                    f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
                                    *installed.bridge_task.FORM_FLAGS], env=installed.bridge_task.FORM_ENV)
        try:
            result = exercise_grid(server, title, duration)
        finally:
            shutdown(browser)
    finally:
        server.close()
    emit(str(ttl), seed, run, dict(result, wall_ttl_ms=ttl, wall_duration_s=duration))


def main() -> None:
    if os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted":
        raise SystemExit("GitHub-hosted desktop required")
    os.environ.pop("COMPUTER_USE_MACOS_DRIVER", None)
    if sys.platform != "darwin":
        installed.demo_platform.install_calc(installed.bridge_task)
    if sys.argv[1] == "grid":
        for seed, run in TRIALS:
            for ttl in (200, 300, 4000):
                try:
                    grid(seed, run, ttl)
                except (ComputerUseError, OSError, ValueError, subprocess.TimeoutExpired) as error:
                    emit(str(ttl), seed, run, {"error": str(error)})
        return
    with tempfile.TemporaryDirectory() as folder:
        home = Path(folder)
        env = installed.settings(home, "")
        env.pop("OPENROUTER_API_KEY")
        app = subprocess.Popen([sys.argv[1]], env=env)
        try:
            asyncio.run(stops(home, app))
        finally:
            shutdown(app)


if __name__ == "__main__":
    main()
