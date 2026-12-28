import io
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
from unittest.mock import AsyncMock, Mock, patch

import pytest
from PIL import Image, ImageDraw

import measure_desktop as desk


def test_trials() -> None:
    assert list(desk.TRIALS) == [(1, 0), (1, 1), (2, 1), (3, 1), (1, 2), (2, 2), (3, 2), (1, 3), (2, 3), (3, 3)]


def test_target_is_in_the_window_image() -> None:
    pixels = Image.new("RGB", (800, 600), "#3b77f3")
    buf = io.BytesIO()
    pixels.save(buf, "PNG")
    assert desk.target(buf.getvalue()) is None
    ImageDraw.Draw(pixels).rectangle((130, 70, 190, 130), fill="#2f6bff")
    buf = io.BytesIO()
    pixels.save(buf, "PNG")
    assert desk.target(buf.getvalue()) == (160, 100)


@pytest.mark.parametrize(("phase", "task"), [("done", "a"), ("stopped", "b")])
async def test_stop_requires_the_same_task(phase: str, task: str) -> None:
    remote = AsyncMock()
    remote.begin.return_value = {"phase": "working", "task": "a"}
    remote.stop.return_value = {"phase": phase, "task": task}
    with pytest.raises(RuntimeError):
        await desk.interrupt(remote)


async def test_stop_timing_excludes_startup() -> None:
    remote = AsyncMock()
    remote.begin.return_value = {"phase": "working", "task": "a"}
    remote.stop.return_value = {"phase": "stopped", "task": "a"}
    with patch.object(desk.time, "perf_counter", side_effect=[100, 100.025]):
        assert await desk.interrupt(remote) == 25
    remote.begin.return_value = {"phase": "failed"}
    with pytest.raises(RuntimeError):
        await desk.interrupt(remote)


def test_age_bound_uses_observed_receipts() -> None:
    assert desk.age_bounds([(999, 1003), (1100, 1104)], [1006, 1120]) == [3, 16]
    assert desk.age_bounds([(999, 1003)], [1003]) == [0]
    assert desk.age_bounds([(999, 1003)], []) == []
    assert desk.age_bounds([(999, 1003)], [950]) == []


async def test_app_exit_and_incremental_output(tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="exited"):
        await desk.stops(tmp_path, Mock())
    (tmp_path / "mcp.json").touch()
    with patch.object(desk, "RemoteControl", return_value=AsyncMock()), \
         patch.object(desk, "interrupt", return_value=25), patch("builtins.print") as output:
        await desk.stops(tmp_path, Mock())
        assert output.call_count == 10
        assert output.call_args.kwargs["flush"]


def test_window_timeout() -> None:
    with patch.object(desk, "Computer") as driver, patch.object(desk.time, "monotonic", side_effect=[0, 20, 60]), \
         patch.object(desk.time, "sleep") as pause:
        driver.return_value.__enter__.return_value.list_apps.return_value = []
        with pytest.raises(TimeoutError):
            desk.exercise_grid(Mock(), "Grid", 10)
        pause.assert_called_once()


@pytest.mark.parametrize(("system", "ref"), [("darwin", 7), ("linux", 0), ("win32", 0)])
def test_only_click_the_observed_window_during_the_trial(system: str, ref: int) -> None:
    page = {"finished": False, "clicks": [], "metrics": {}}
    server = Mock()
    server.result.return_value = page
    with patch.object(desk, "Computer") as driver, patch.object(desk.time, "monotonic", side_effect=[0, 1, 21, 23]), \
         patch.object(desk, "target", return_value=(8, 4)):
        computer = driver.return_value.__enter__.return_value
        computer.list_apps.return_value = [Mock(id=5, window_titles=["Grid"])]
        window = computer.app.return_value
        window.read.return_value.screenshot = b"frame"
        computer.list_windows.return_value.windows = [Mock(title="Other", window_ref=0), Mock(title="Grid", window_ref=7)]
        with patch.object(desk.sys, "platform", system):
            desk.exercise_grid(server, "Grid", 10)
            server.result.return_value = {}
            with patch.object(desk.time, "monotonic", side_effect=[0, 0, 23]), pytest.raises(TimeoutError, match="page"):
                desk.exercise_grid(server, "Grid", 10)
        window.read.assert_any_call(view="image", window=ref)
        window.click.assert_called_once_with(at=(8, 4), window=ref)


@pytest.mark.parametrize(("ttl", "seconds"), [(200, 10), (300, 10), (4000, 60)])
def test_requested_grid_lifetime_in_wall_time(ttl: int, seconds: int) -> None:
    with patch.object(desk.tempfile, "mkdtemp", return_value="trial"), patch.object(desk, "exercise_grid", return_value={}), \
         patch.object(desk.subprocess, "Popen") as launch, patch.object(desk, "emit") as output, \
         patch.object(desk, "DemoServer", return_value=Mock(start=Mock(return_value=Mock(url="http://localhost/")))):
        desk.grid(1, 2, ttl)
        assert output.call_args.args[3]["wall_ttl_ms"] == ttl
        assert output.call_args.args[3]["wall_duration_s"] == seconds
        output.reset_mock()
        launch.return_value.wait.side_effect = [desk.subprocess.TimeoutExpired("browser", 10), 0]
        with pytest.raises(desk.subprocess.TimeoutExpired):
            desk.grid(1, 2, ttl)
        launch.return_value.kill.assert_called_once()
        assert launch.return_value.wait.call_count == 3
        output.assert_not_called()
    url = next(a[6:] for a in launch.call_args.args[0] if a.startswith("--app="))
    params = parse_qs(urlsplit(url).query)
    scale = float(params["timescale"][0])
    assert float(params["duration"][0]) / scale == seconds
    assert float(params["ttl"][0]) * 1000 / scale == ttl


def test_driver_and_app_use_installed_paths() -> None:
    with patch.dict(desk.os.environ, {}, clear=True), pytest.raises(SystemExit):
        desk.main()
    with patch.dict(desk.os.environ, {"RUNNER_ENVIRONMENT": "github-hosted"}), \
         patch.object(desk.sys, "platform", "win32"), patch.object(desk.installed.demo_platform, "install_calc") as install, \
         patch.object(desk.sys, "argv", ["check", "grid"]), patch.object(desk, "grid") as grid:
        grid.side_effect = [TimeoutError("grid window"), *([None] * 29)]
        with patch.object(desk, "emit") as output:
            desk.main()
            output.assert_called_once_with("200", 1, 0, {"error": "grid window"})
        install.assert_called_once()
        assert grid.call_count == 30
        desk.sys.argv[1] = "test-app"
        with patch.object(desk.subprocess, "Popen") as app, patch.object(desk, "stops") as stops:
            desk.main()
            stops.assert_awaited_once()
            assert app.call_args.args[0] == ["test-app"]
            assert "OPENROUTER_API_KEY" not in app.call_args.kwargs["env"]
