"""Regression tests for qa/live/instant_bench.py isolation, output safety, effect matching, and exit codes."""

from __future__ import annotations

import importlib.util
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

import pytest

from openskydive_bridge import session as session_mod
from openskydive_bridge.instant import MARKER_SENT, MARKER_VERIFIED, TIMING_PREFIX, Target

_BENCH_PATH = Path(__file__).resolve().parents[2] / "qa" / "live" / "instant_bench.py"


def _load_bench():
    spec = importlib.util.spec_from_file_location("instant_bench_under_test", _BENCH_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


bench = _load_bench()


@pytest.fixture(autouse=True)
def _pin_darwin(monkeypatch):
    monkeypatch.setattr(session_mod, "PLATFORM", "darwin")


class _SimulatedBrowserDesktop:
    """Fake Desktop that emits realistic BrowserEvents into FixtureServer when called."""

    def __init__(self, server, *, state: dict[str, Any] | None = None, fail_setup_zoom: bool = False):
        self.server = server
        self.calls: list[tuple[str, str]] = []
        self.state = state if state is not None else {"tab": "T3", "dpr": 1.0, "width": 680, "zoom_count": 0}
        self.fail_setup_zoom = fail_setup_zoom

    @asynccontextmanager
    async def turn(self):
        yield

    async def call(self, title: str, code: str, *, front_keys: bool = False) -> Mapping[str, Any]:
        self.calls.append((title, code))
        now = time.perf_counter()
        tabs = bench.W2_TABS
        if 'press_key("ctrl+tab"' in code:
            nxt = tabs[(tabs.index(self.state["tab"]) + 1) % len(tabs)]
            self.state["tab"] = nxt
            self.server.record(
                bench.BrowserEvent(ts=now, win="W2", tab=nxt, kind="tab_visible", dpr=self.state["dpr"], width=self.state["width"], visible=True)
            )
            return {"content": [{"type": "text", "text": f"{TIMING_PREFIX}lookup=2.0 input=5.0 verify=1.5\n{MARKER_VERIFIED}"}], "isError": False}
        if 'press_key("ctrl+shift+tab"' in code:
            prv = tabs[(tabs.index(self.state["tab"]) - 1) % len(tabs)]
            self.state["tab"] = prv
            self.server.record(
                bench.BrowserEvent(ts=now, win="W2", tab=prv, kind="tab_visible", dpr=self.state["dpr"], width=self.state["width"], visible=True)
            )
            return {"content": [{"type": "text", "text": f"{TIMING_PREFIX}lookup=2.0 input=5.0 verify=1.5\n{MARKER_VERIFIED}"}], "isError": False}
        if 'press_key("cmd+="' in code:
            self.state["zoom_count"] += 1
            if not (self.fail_setup_zoom and self.state["zoom_count"] >= 2):
                self.state["dpr"] = round(self.state["dpr"] + 0.1, 2)
                self.state["width"] = self.state["width"] - 60
                self.server.record(
                    bench.BrowserEvent(ts=now, win="W2", tab=self.state["tab"], kind="zoom_changed", dpr=self.state["dpr"], width=self.state["width"], visible=True)
                )
            return {"content": [{"type": "text", "text": f"{TIMING_PREFIX}lookup=2.0 input=4.0\n{MARKER_SENT}"}], "isError": False}
        if 'press_key("cmd+-' in code:
            self.state["dpr"] = round(self.state["dpr"] - 0.1, 2)
            self.state["width"] = self.state["width"] + 60
            self.server.record(
                bench.BrowserEvent(ts=now, win="W2", tab=self.state["tab"], kind="zoom_changed", dpr=self.state["dpr"], width=self.state["width"], visible=True)
            )
            return {"content": [{"type": "text", "text": f"{TIMING_PREFIX}lookup=2.0 input=4.0\n{MARKER_SENT}"}], "isError": False}
        if 'press_key("cmd+0' in code:
            self.state["dpr"] = 1.0
            self.state["width"] = 680
            self.server.record(
                bench.BrowserEvent(ts=now, win="W2", tab=self.state["tab"], kind="zoom_changed", dpr=1.0, width=680, visible=True)
            )
            return {"content": [{"type": "text", "text": f"{TIMING_PREFIX}lookup=2.0 input=4.0\n{MARKER_SENT}"}], "isError": False}
        return {"content": [{"type": "text", "text": MARKER_SENT}], "isError": False}

    async def close(self) -> None:
        return


def _fake_launcher_ready(server, *, pid: int = 4242):
    now = time.perf_counter()
    for tab, vis in (("T1", False), ("T2", False), ("T3", True)):
        server.record(bench.BrowserEvent(ts=now, win="W2", tab=tab, kind="ready", dpr=1.0, width=680, visible=vis))
    return SimpleNamespace(pid=pid), None


@pytest.mark.asyncio
async def test_p1_unrelated_chrome_window_between_samples_aborts_with_zero_writes():
    """P1: Switching to an unrelated Chrome window (202) after startup bound W2 (101) must never dispatch to 202."""
    w2 = Target("Google Chrome", window=101, title="InstantBench W2-T3")
    unrelated = Target("Google Chrome", window=202, title="Personal Email - Google Chrome")
    reads = {"n": 0}

    def reader() -> Target:
        reads["n"] += 1
        # Startup read sees W2 (101); every subsequent sample read sees unrelated Chrome window (202).
        return w2 if reads["n"] == 1 else unrelated

    desktops: list[_SimulatedBrowserDesktop] = []

    def make_desktop():
        # Populated with a dummy server; _run_benchmark creates its own server, so no events needed here.
        d = _SimulatedBrowserDesktop(None)
        desktops.append(d)
        return d

    report = await bench._run_benchmark(
        samples_per_action=1,
        out_dir=None,
        desktop_factory=make_desktop,
        target_reader_override=reader,
        pid_reader=lambda win: 4242 if win == 101 else 9999,
        launcher=lambda srv: _fake_launcher_ready(srv, pid=4242),
        confirm_window_switcher=lambda srv, prof: None,
        settle_s=0.0,
        event_wait_s=0.05,
    )

    assert len(desktops) == 1
    assert desktops[0].calls == []
    assert report["planner_calls"] == 0
    assert report["cold_start"]["dispatch_outcome"] == "aborted_focus_mismatch"
    assert report["cold_start"]["effect_status"] == "not_dispatched"
    assert report["cold_start"]["failed"] is True
    assert report["confirm_window_switch_check"]["passed"] is False
    assert bench.exit_code_for_report(report) == 1


W1, W2 = (Target("Google Chrome", window=n, title=f"InstantBench {title}") for n, title in ((100, "W1-A"), (101, "W2-T3")))


@pytest.mark.parametrize("reads", [[W2], [None, W2], [W1, None, W2]], ids=["at once", "no window yet", "the other window first"])
def test_the_benchmark_waits_for_its_window_to_come_to_the_front(reads):
    left = list(reads)
    assert bench._window_in_front(lambda: left.pop(0), tries=len(reads)) == W2
    assert left == []


@pytest.mark.parametrize("shown", [None, W1])
def test_the_benchmark_ends_when_its_window_does_not_come_to_the_front(shown):
    with pytest.raises(RuntimeError, match="Expected frontmost isolated W2 browser window"):
        bench._window_in_front(lambda: shown, tries=2)


@pytest.mark.asyncio
async def test_p1_unrelated_chrome_window_during_recheck_aborts_with_zero_writes():
    """P1: Even if W2 (101) was frontmost at sample start, switching to unrelated Chrome window (202)
    before recheck() must abort inside Session with zero writes."""
    w2 = Target("Google Chrome", window=101, title="InstantBench W2-T3")
    unrelated = Target("Google Chrome", window=202, title="Personal Email - Google Chrome")
    reads = {"n": 0}

    def reader() -> Target:
        reads["n"] += 1
        # Read 1: startup bind; Read 2: pre_target check; Read 3: Session._instant_step; Read 4+: recheck -> switched!
        return w2 if reads["n"] <= 3 else unrelated

    desktops: list[_SimulatedBrowserDesktop] = []

    def make_desktop():
        d = _SimulatedBrowserDesktop(None)
        desktops.append(d)
        return d

    report = await bench._run_benchmark(
        samples_per_action=1,
        out_dir=None,
        desktop_factory=make_desktop,
        target_reader_override=reader,
        pid_reader=lambda win: 4242 if win == 101 else 9999,
        launcher=lambda srv: _fake_launcher_ready(srv, pid=4242),
        confirm_window_switcher=lambda srv, prof: None,
        settle_s=0.0,
        event_wait_s=0.05,
    )

    assert len(desktops) == 1
    assert desktops[0].calls == []
    assert report["planner_calls"] == 0
    assert report["cold_start"]["dispatch_outcome"] == "not_run"
    assert report["cold_start"]["unexpected_outcome"] is True
    assert report["cold_start"]["failed"] is True
    assert bench.exit_code_for_report(report) == 1


@pytest.mark.asyncio
async def test_p1_reusing_out_dir_preserves_existing_files_across_multiple_runs(tmp_path):
    """P1: Running twice against an --out directory containing sentinel files must leave them untouched."""
    existing_logs = tmp_path / "run_logs"
    existing_logs.mkdir()
    sentinel_nested = existing_logs / "unrelated.txt"
    sentinel_nested.write_text("keep-me-nested", encoding="utf-8")
    sentinel_root = tmp_path / "sentinel.txt"
    sentinel_root.write_text("keep-me-root", encoding="utf-8")

    w2 = Target("Google Chrome", window=101, title="InstantBench W2-T3")
    w3 = Target("Google Chrome", window=303, title="InstantBench W3-C")

    run_dirs: list[Path] = []
    for _ in range(2):
        active = [w2]
        holder: list[Any] = []

        def make_launcher(srv):
            holder.append(srv)
            return _fake_launcher_ready(srv, pid=4242)

        class _BoundDesktop(_SimulatedBrowserDesktop):
            def __init__(self):
                super().__init__(None)

            async def call(self, title: str, code: str, *, front_keys: bool = False) -> Mapping[str, Any]:
                self.server = holder[0]
                return await super().call(title, code)

        report = await bench._run_benchmark(
            samples_per_action=1,
            out_dir=tmp_path,
            desktop_factory=_BoundDesktop,
            target_reader_override=lambda: active[0],
            pid_reader=lambda win: 4242 if win in (101, 303) else 9999,
            launcher=make_launcher,
            confirm_window_switcher=lambda srv, prof: active.__setitem__(0, w3),
            settle_s=0.0,
            event_wait_s=0.1,
        )
        assert bench.exit_code_for_report(report) == 0
        run_dir = Path(report["run_dir"])
        assert run_dir.parent == tmp_path
        assert (run_dir / "report.json").exists()
        assert (run_dir / "summary.md").exists()
        assert list((run_dir / "run_logs").glob("*.jsonl"))
        run_dirs.append(run_dir)

    assert run_dirs[0] != run_dirs[1]
    assert sentinel_nested.read_text(encoding="utf-8") == "keep-me-nested"
    assert sentinel_root.read_text(encoding="utf-8") == "keep-me-root"


def test_p2_evaluate_effect_validates_tab_direction_zoom_direction_and_reset_baseline():
    """P2: Event matcher rejects wrong tab direction, unchanged DPR, and wrong zoom direction."""
    t0 = 100.0

    # Tab switch from T1: advancing should select T2, NOT T3.
    st = bench.BrowserState(active_tab="T1", base_dpr=1.0, base_width=680, cur_dpr=1.0, cur_width=680)
    wrong_tab = bench.evaluate_effect(
        "next_tab",
        state=st,
        events_after=[bench.BrowserEvent(ts=t0 + 0.05, win="W2", tab="T3", kind="tab_visible", dpr=1.0, width=680)],
        t_submit=t0,
    )
    assert wrong_tab.effect_status == "wrong_effect"
    assert wrong_tab.visible_effect_ms is None

    # Correct next_tab from T3 -> T1.
    right_tab = bench.evaluate_effect(
        "next_tab",
        state=st,
        events_after=[bench.BrowserEvent(ts=t0 + 0.06, win="W2", tab="T1", kind="tab_visible", dpr=1.0, width=680)],
        t_submit=t0,
    )
    assert right_tab.effect_status == "matched"
    assert right_tab.visible_effect_ms == 60.0

    # Zoom in with unchanged DPR=1.0 and width=680 -> wrong_effect (not matched!).
    unchanged_zoom = bench.evaluate_effect(
        "zoom_in",
        state=st,
        events_after=[bench.BrowserEvent(ts=t0 + 0.04, win="W2", tab="T1", kind="zoom_changed", dpr=1.0, width=680)],
        t_submit=t0,
    )
    assert unchanged_zoom.effect_status == "wrong_effect"
    assert unchanged_zoom.visible_effect_ms is None

    # Zoom in with actual increase -> matched.
    zoom_up = bench.evaluate_effect(
        "zoom_in",
        state=st,
        events_after=[bench.BrowserEvent(ts=t0 + 0.05, win="W2", tab="T1", kind="zoom_changed", dpr=1.1, width=618)],
        t_submit=t0,
    )
    assert zoom_up.effect_status == "matched"
    assert st.cur_dpr == 1.1

    # Zoom out that actually zoomed IN -> wrong_effect.
    wrong_zoom_dir = bench.evaluate_effect(
        "zoom_out",
        state=st,
        events_after=[bench.BrowserEvent(ts=t0 + 0.05, win="W2", tab="T1", kind="zoom_changed", dpr=1.25, width=544)],
        t_submit=t0,
    )
    assert wrong_zoom_dir.effect_status == "wrong_effect"

    # Reset zoom returning to baseline 1.0 / 680 -> matched.
    reset_ok = bench.evaluate_effect(
        "zoom_reset",
        state=st,
        events_after=[bench.BrowserEvent(ts=t0 + 0.03, win="W2", tab="T1", kind="zoom_changed", dpr=1.0, width=680)],
        t_submit=t0,
    )
    assert reset_ok.effect_status == "matched"
    assert reset_ok.visible_effect_ms == 30.0

    # No event at all -> no_op (distinct from wrong_effect).
    noop = bench.evaluate_effect("zoom_in", state=st, events_after=[], t_submit=t0)
    assert noop.effect_status == "no_op"


@pytest.mark.asyncio
async def test_p2_zoom_reset_flags_setup_failure_when_setup_zoom_does_not_apply():
    """P2: zoom_reset must verify setup zoom_in actually moved off baseline before measuring reset."""
    w2 = Target("Google Chrome", window=101, title="InstantBench W2-T3")
    w3 = Target("Google Chrome", window=303, title="InstantBench W3-C")
    active = [w2]
    holder: list[Any] = []

    class _FailSetupZoomDesktop(_SimulatedBrowserDesktop):
        def __init__(self):
            super().__init__(None, fail_setup_zoom=True)

        async def call(self, title: str, code: str, *, front_keys: bool = False) -> Mapping[str, Any]:
            self.server = holder[0]
            return await super().call(title, code)

    report = await bench._run_benchmark(
        samples_per_action=1,
        out_dir=None,
        desktop_factory=_FailSetupZoomDesktop,
        target_reader_override=lambda: active[0],
        pid_reader=lambda win: 4242 if win in (101, 303) else 9999,
        launcher=lambda srv: (holder.append(srv) or _fake_launcher_ready(srv, pid=4242)),
        confirm_window_switcher=lambda srv, prof: active.__setitem__(0, w3),
        settle_s=0.0,
        event_wait_s=0.05,
    )

    reset_row = report["warm_samples"]["zoom_reset"][0]
    assert reset_row["effect_status"] == "setup_failed"
    assert reset_row["failed"] is True
    assert report["warm_summary"]["zoom_reset"]["setup_failures"] == 1
    assert report["warm_summary"]["zoom_reset"]["failures"] == 1
    assert bench.exit_code_for_report(report) == 1


def test_p2_summary_and_cli_exit_code_catch_aborts_and_failed_safety_checks(monkeypatch):
    """P2: Synthetic abort rows count as failures, and main() returns nonzero on failed safety checks."""
    summary = bench._summarize_samples([{"outcome": "abort", "failed": False, "no_op": True}])
    assert summary["unexpected_outcomes"] == 1
    assert summary["failures"] == 1

    mock_report = {
        "platform": "darwin",
        "machine": "arm64",
        "planner_calls": 0,
        "cold_start": {
            "bridge_outcome": "done",
            "dispatch_outcome": "verified",
            "effect_status": "matched",
            "unexpected_outcome": False,
            "failed": False,
            "wrong_window_events": 0,
            "visible_effect_ms": 100.0,
            "submit_to_done_ms": 200.0,
            "fixture_to_done_ms": 100.0,
        },
        "warm_summary": {
            "next_tab": bench._summarize_samples([
                {
                    "bridge_outcome": "done",
                    "dispatch_outcome": "verified",
                    "effect_status": "matched",
                    "unexpected_outcome": False,
                    "failed": False,
                    "wrong_window_events": 0,
                    "visible_effect_ms": 100.0,
                    "submit_to_done_ms": 200.0,
                    "fixture_to_done_ms": 100.0,
                }
            ])
        },
        "confirm_window_switch_check": {"passed": False},
    }

    async def fake_run(samples, out):
        return mock_report

    monkeypatch.setattr(bench, "_run_benchmark", fake_run)
    assert bench.main(["--samples", "1"]) == 1

    mock_report["confirm_window_switch_check"] = {"passed": True}
    assert bench.main(["--samples", "1"]) == 0
