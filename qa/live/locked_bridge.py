"""The bridge with the test's apps as the only ones the agent may use, and cloud voice still available.

Private mode turns cloud voice off, so a spoken run cannot use ``--private-app``. This scope applies Private mode's
check of the code to each test app:  python locked_bridge.py Calculator Dictionary
"""

import datetime as dt
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass

from openskydive_bridge import __main__ as bridge
from openskydive_bridge.app_notes import AppNotes
from openskydive_bridge.scope import EveryApp, OneApp

TEST_APPS = frozenset({"Calculator", "Dictionary", "Google Chrome for Testing", "python"})  # python: background_front.py's window
_RULE = (
    "This is a test: only these apps are shared with you: {apps}. Get one with computer.app(\"<its name>\"), written "
    "exactly so, one app per call, and do everything through that handle. Any other use of computer is refused, "
    "including desktop screenshots, other apps and the app list. Imports and hidden names are refused too. "
    "Today is {today}."
)
_REFUSAL = "Not run: this test shares only {apps}, one app per call, and this code could reach past them."


@dataclass(frozen=True)
class LockedApps(EveryApp):
    """Only code that provably stays in one of ``apps`` may run."""

    apps: tuple[str, ...]

    def _names(self) -> str:
        return ", ".join(json.dumps(app) for app in self.apps)

    def refusal(self, code: str) -> str | None:
        if any(OneApp(app).refusal(code) is None for app in self.apps):
            return None
        return _REFUSAL.format(apps=self._names())

    def instructions(self, request: str) -> str:
        today = f"{dt.date.today():%A, %d %B %Y}"  # the agent's prompt reads the clock with an import, refused here
        return _RULE.format(apps=self._names(), today=today) + "\n\n" + request

    def notes_for(self, notes: AppNotes, request: str, front_app: str) -> dict[str, Sequence[str]]:
        return {app: texts for app, texts in notes.items() if texts and app in self.apps}


def locked(apps: Sequence[str]) -> LockedApps:
    if not apps or not set(apps) <= TEST_APPS:
        raise SystemExit(f"Name one or more of the test's own apps: {', '.join(sorted(TEST_APPS))}")
    return LockedApps(tuple(apps))


def main(apps: Sequence[str]) -> int:
    scope = locked(apps)
    bridge._scope = lambda args: scope
    return bridge.main([])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
