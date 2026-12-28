"""Which apps run commands is read once when the bridge starts, so the first command does not wait for all of that read.

An instant command asks no model, so nothing else gives the slow first read time. On a cold Mac it took more than the
10 s that a step waits for it (issue 792).
"""

import asyncio
import io
import json
import subprocess
import sys
import threading
from dataclasses import replace

import pytest

from openskydive_bridge import __main__ as bridge
from openskydive_bridge import authorizer, runs_commands
from openskydive_bridge.fake_agent import DemoDesktop
from openskydive_bridge.redact import Redactor
from openskydive_bridge.runs_commands import Apps, names

from .test_server import EOF_LINE, START, Pipe
from .test_terminal_input_asks import MAC, Steps

WRITE = ("Write", 'computer.app("Notes").type_text("Milk")')
SOON = 5.0  # a wait that ends as soon as it can; only a failing test takes this long


class ColdApps:
    """A computer whose first read ends when ``warm`` is set; those after it are quick."""

    def __init__(self, *answers: Apps | Exception):
        self.answers, self.reads = list(answers), 0
        self.begun, self.warm = threading.Event(), threading.Event()

    def __call__(self) -> Apps:
        self.reads += 1
        cold = self.reads == 1
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        self.begun.set()
        if cold:
            self.warm.wait(SOON)
        if isinstance(answer, Exception):
            raise answer
        return answer


class ColdWindows(ColdApps):
    """One that tells of a step's own apps at once, as WindowsApps does."""

    def of(self, wanted: frozenset[str], front: bool) -> Apps:
        return MAC


class Writer:
    """An agent that asks no model: it sends its one step at once."""

    def __init__(self):
        self.notes = []

    async def run(self, query, conversation_id, emit, authorize):
        self.notes.append(await authorize(*WRITE))
        return "Written."

    async def close(self):
        return None


class Bridge:
    """The real start-up (``__main__._run``) with ``apps`` for this computer's reader and nothing of its desktop."""

    def __init__(self, monkeypatch, apps, *flags, agent=None, safe=False):
        self.agent, self.pipe, self.out, self.made = agent or Writer(), Pipe(), io.StringIO(), 0

        def reader():
            self.made += 1
            return apps
        for name in ("_one_session", "_live_voice", "_hands_off", "_show"):
            monkeypatch.setattr(bridge, name, lambda *_: None)
        for name in ("desktop_foreground", "screen_size", "_run_log_folder"):
            monkeypatch.setattr(bridge, name, lambda: None)
        monkeypatch.setattr(bridge, "bar_in_front_reader", lambda pid: None)
        monkeypatch.setattr(bridge.instant, "enabled", lambda env: False)
        monkeypatch.setattr(bridge.instant, "desktop_target_reader", lambda foreground: None)
        monkeypatch.setattr(bridge, "command_apps_reader", reader)
        monkeypatch.setattr(bridge, "_agent", lambda *_: self.agent)
        monkeypatch.setattr(bridge, "_desktop", lambda args: DemoDesktop(step_delay=0))
        monkeypatch.setattr(bridge, "stdin_reader", lambda on_end: self.pipe.read_line)
        monkeypatch.setattr(bridge, "claim_stdout", lambda: self.out)
        monkeypatch.setattr(bridge, "end_within", lambda seconds: None)  # it ends the whole process, tests included
        monkeypatch.setattr(bridge, "let_go_within", lambda seconds, late: lambda: None)
        self.running = asyncio.create_task(bridge._run(bridge._arguments([*([] if safe else ["--no-confirm"]), *flags]), Redactor.from_env({})))

    def said(self, kind):
        return [event for event in map(json.loads, self.out.getvalue().splitlines()) if event["type"] == kind]

    async def until(self, condition):
        async with asyncio.timeout(SOON):
            while not condition():
                await asyncio.sleep(0.005)

    async def close(self):
        self.pipe.write(EOF_LINE)
        await self.running


async def test_the_first_command_waits_for_the_read_that_began_with_the_bridge(monkeypatch):
    apps = ColdApps(MAC)
    app = Bridge(monkeypatch, apps, safe=True)
    await app.until(apps.begun.is_set)  # with no command yet
    app.pipe.write(START)
    await app.until(lambda: app.said("thinking"))  # the bridge starts and takes commands meanwhile
    await asyncio.sleep(0.05)
    assert apps.reads == 1 and app.agent.notes == []  # it waits, and begins no read beside that one
    apps.warm.set()
    await app.until(lambda: app.said("done"))
    assert app.agent.notes == [None]
    await app.close()


async def test_a_first_read_longer_than_the_limit_is_no_failure_when_it_began_before_the_command(monkeypatch):
    monkeypatch.setattr(authorizer, "READ_APPS_S", 1.0)

    class SlowApps(ColdApps):
        def __call__(self) -> Apps:
            threading.Timer(1.5, self.warm.set).start()
            return super().__call__()
    app = Bridge(monkeypatch, SlowApps(MAC), safe=True)
    await asyncio.sleep(1.0)
    app.pipe.write(START)
    await app.until(lambda: app.agent.notes)
    assert app.agent.notes == [None]
    await app.close()


async def test_a_first_command_is_still_not_run_when_the_read_does_not_end_in_time(monkeypatch):
    monkeypatch.setattr(authorizer, "READ_APPS_S", 0.05)
    apps = ColdApps(MAC)
    app = Bridge(monkeypatch, apps, safe=True)
    await app.until(apps.begun.is_set)
    app.pipe.write(START)
    await app.until(lambda: app.agent.notes)
    assert app.agent.notes == [authorizer.APPS_NOT_READ]
    apps.warm.set()
    await app.close()


async def test_an_early_read_that_fails_is_logged_and_the_first_command_reads_again(monkeypatch, caplog):
    apps = ColdApps(OSError("lsappinfo named no running app"), MAC)
    apps.warm.set()
    app = Bridge(monkeypatch, apps, safe=True)
    await app.until(lambda: "lsappinfo named no running app" in caplog.text)
    app.pipe.write(START)
    await app.until(lambda: app.said("done"))
    assert app.agent.notes == [None] and apps.reads == 2
    await app.close()


async def test_the_demo_reads_no_apps(monkeypatch):
    apps = ColdApps(MAC)
    app = Bridge(monkeypatch, apps, "--fake")
    app.pipe.write(START)
    await app.until(lambda: app.said("done"))
    assert app.made == 0 and apps.reads == 0
    await app.close()


def steps_with(apps) -> Steps:
    steps = Steps("text area Note", confirm=True)
    steps.authorize._commands._read = apps  # noqa: SLF001
    return steps


async def test_the_first_step_is_judged_by_the_apps_of_now():
    """The early read may be minutes old: this app has got a command line since."""
    apps = ColdApps(MAC, replace(MAC, commands=names(["Notes"]), others=frozenset(), open=True))
    apps.warm.set()
    steps = steps_with(runs_commands.ReadAhead(apps))
    await steps.step(*WRITE)
    assert len(steps.questions) == 1


async def test_a_later_task_does_not_wait_for_an_early_read_that_hangs(monkeypatch):
    apps = ColdApps(MAC)
    ahead = runs_commands.ReadAhead(apps)
    with monkeypatch.context() as short:
        short.setattr(authorizer, "READ_APPS_S", 0.05)
        assert await steps_with(ahead).step(*WRITE) == authorizer.APPS_NOT_READ
    assert await steps_with(ahead).step(*WRITE) != authorizer.APPS_NOT_READ
    apps.warm.set()


@pytest.mark.parametrize("cls, waits", [(ColdWindows, False), (ColdApps, True)])
async def test_only_a_reader_that_cannot_tell_of_one_app_makes_a_step_wait_for_all(cls, waits, monkeypatch):
    monkeypatch.setattr(authorizer, "READ_APPS_S", 0.2)
    apps = cls(MAC)
    note = await steps_with(runs_commands.ReadAhead(apps)).step(*WRITE)
    assert (note == authorizer.APPS_NOT_READ) is waits
    apps.warm.set()


def test_a_read_that_hangs_does_not_keep_the_bridge_from_ending():
    code = "import threading; from openskydive_bridge.runs_commands import ReadAhead; ReadAhead(threading.Event().wait)"
    assert subprocess.run([sys.executable, "-c", code], timeout=20).returncode == 0
