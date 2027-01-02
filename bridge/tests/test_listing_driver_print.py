"""The task's app listing when the driver prints what computer.list_apps() returns by itself.

The macOS driver this repository pins (computer-use a42ba925, since 678fea4) prints every public read's result:
``computer.list_apps()`` prints the whole list of apps, installed ones included, before the lines the bridge's own
listing code prints. On a Mac that list was over 8000 characters, so a listing cut to LISTING_CAP before its lines
were picked out kept none of the bridge's own: no app was given, and the first look found none. The driver before it
(8f79c0b) prints nothing by itself. Both are read the same way. The app names here are made up.
"""

from types import SimpleNamespace

import pytest

from openskydive_bridge import driver_patches
from openskydive_bridge.first_look import look_code, running_apps
from openskydive_bridge.open_first import CLOSED_MARK
from openskydive_bridge.restart import APPS_NOTE, LISTING_CAP, MORE_APPS, Refresher, with_apps

from .test_first_look import Toolkit, agent_with, run_asked


@pytest.fixture(autouse=True)
def _a_driver_without_a_read_limit(monkeypatch):
    """Whatever driver is installed: on Windows the patched one (0072) adds ``_read_within`` to the first look's call."""
    monkeypatch.setattr(driver_patches, "offers_read_within", lambda: False)


def _choice(n: int, running: bool) -> str:
    return (f"AppChoice(id='com.example.app{n:03d}', display_name='Example App {n:03d}', is_running={running}, "
            f"visible_window_count={int(running)}, aliases=('Example {n:03d}',), identifier='com.example.app{n:03d}')")


# What the driver prints by itself for computer.list_apps(): a pformat of every app, one per line.
PRINTED = "[" + ",\n ".join(_choice(n, n % 7 == 0) for n in range(80)) + "]"
OURS = "'Zephyr Notes' 1 window(s)\n'Quillbox' 2 window(s), also 'Quill'\n'Dockhand' 0 window(s)"
CLOSED = "'Lanternfish' 0 window(s), also 'Lantern'"
NEW, OLD = PRINTED + "\n" + OURS, OURS


def test_the_driver_s_own_print_is_longer_than_the_cap():
    assert len(PRINTED) > LISTING_CAP  # as on the Mac: the bridge's own lines come after the cap


class Driver:
    def __init__(self, text):
        self.text = text

    async def call(self, name, inputs):
        raise AssertionError("no call of the model's")

    async def connection_call(self, name, inputs):
        closed = f"\n{CLOSED_MARK}\n{CLOSED}" if CLOSED_MARK in inputs["code"] else ""
        return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=self.text + closed)])


class Looks:
    async def may_look(self, code):
        return None


def _refresher(text):
    return Refresher(Driver(text).call, Driver(text).connection_call, lambda: Looks())


@pytest.mark.parametrize("text", [NEW, OLD], ids=["prints-itself", "prints-nothing"])
@pytest.mark.parametrize("closed", [None, "Lanternfish"], ids=["running", "with-closed"])
async def test_the_listing_is_the_bridge_s_own_lines_whatever_the_driver_prints(text, closed):
    r = _refresher(text)
    listing = await r.opening(closed=closed)
    assert listing == OURS
    assert [(name, windows) for name, windows, _ in running_apps(listing) if windows] == [("Zephyr Notes", 1),
                                                                                         ("Quillbox", 2)]
    told = with_apps("In Zephyr Notes, add a line", listing)
    assert told.startswith(APPS_NOTE) and "AppChoice" not in told and "Example App" not in told
    if closed:
        assert r.closed_apps == [("Lanternfish", 0, ("Lantern",))]


async def test_a_listing_with_none_of_the_bridge_s_lines_gives_the_model_nothing():
    """The model is told that an app not listed is not running: it is never told so about an empty list."""
    for text in (PRINTED, PRINTED + "\n" + "x" * 5000):
        listing = await _refresher(text).opening()
        assert listing is None
        assert with_apps("open Zephyr Notes", listing) == "open Zephyr Notes"
    assert with_apps("open Zephyr Notes", MORE_APPS) == "open Zephyr Notes"


async def test_a_long_listing_of_the_bridge_s_own_lines_is_cut_at_a_line_and_says_so():
    many = "\n".join(f"'Made Up {n:03d}' 1 window(s)" for n in range(200))
    listing = await _refresher(PRINTED + "\n" + many).opening()
    assert len(listing) <= LISTING_CAP + len(MORE_APPS) + 1 and listing.endswith("\n" + MORE_APPS)
    assert listing.startswith("'Made Up 000' 1 window(s)")


@pytest.mark.parametrize("text", [NEW, OLD], ids=["prints-itself", "prints-nothing"])
async def test_the_first_look_reads_the_app_the_request_names_whatever_the_driver_prints(text):
    toolkit, sent, asked = Toolkit(read="Window 0: \"Zephyr Notes\".\nTree: full\n0 text field Body", listing=text), [], []
    agent = agent_with(toolkit, sent)
    await run_asked(agent, "In Zephyr Notes, add a line", asked)
    assert toolkit.calls == [{"title": "Read Zephyr Notes", "code": look_code("Zephyr Notes")}]
    assert "'Zephyr Notes' 1 window(s)" in sent[0] and "AppChoice" not in sent[0]


async def test_a_line_longer_than_the_cap_is_never_given_in_part():
    """An app with many other names makes one long line: it is left out whole, never cut inside."""
    aliases = ", ".join(f"'{'Alias%02d ' % n + 'x' * 50}'" for n in range(60))
    long_line = f"'Many Names' 1 window(s), also {aliases}"
    assert len(long_line) > LISTING_CAP
    assert await _refresher(PRINTED + "\n" + long_line).opening() is None
    listing = await _refresher(PRINTED + "\n" + OURS + "\n" + long_line).opening()
    assert listing == OURS + "\n" + MORE_APPS and running_apps(listing)[0][0] == "Zephyr Notes"
