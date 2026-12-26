"""Controlling an app on macOS: what the person is asked, by whom and in which order, and what a no leads to."""

import ctypes
from dataclasses import dataclass, field, replace
from types import SimpleNamespace

import pytest
from tests.test_instant import FakeDesktop, RecordingPlanner, _auto_ack_keys, _wait_for
from tests.test_local_commands import FakeSound, computer

from openskydive_bridge import computer_system, mac_automation
from openskydive_bridge.commands.local import CannotDo, Consent, System
from openskydive_bridge.driver import Driving
from openskydive_bridge.mac_automation import Automation, SystemEvents, set_mac_dark
from openskydive_bridge.protocol import Command, Event
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.session import Session


@dataclass
class Person:
    """Someone at a Mac: what they answered before, and what they answer macOS now."""

    consent: Consent
    says_yes: bool = True
    app: str = "System Events"
    order: list[str] = field(default_factory=list)

    def state(self) -> Consent:
        return self.consent

    def ask(self) -> bool:
        self.order.append("macOS asks")
        return self.says_yes


async def dark_mode_on(person: Person, *, allow: bool = True, words: str = "dark mode on") -> tuple[str, list[str], list[str]]:
    """(what is said at the end, what openSkydive asked, what reached the agent)"""
    events: list[Event] = []
    planner = RecordingPlanner()
    system = System(lock=None, set_dark=lambda dark: person.order.append(f"dark {dark}"), dark_needs=person, screenshot=None)
    session = Session(planner, lambda _: None, confirm=True, driving=Driving(FakeDesktop(), lambda _: None), scope=EveryApp(), instant=True,
                      instant_target=lambda: None, computer=replace(computer(FakeSound()), system=system))
    session._emit = session._to_the_app(_auto_ack_keys(session, events))
    await session.handle(Command("start", {"task": "t", "text": words, "mode": "act"}))
    if person.consent is Consent.NOT_ASKED:
        await _wait_for(events, "confirm")
        question = next(event for event in events if event.type == "confirm")
        assert person.order == []
        await session.handle(Command("answer", {"task": "t", "id": question.fields["id"], "allow": allow}))
    await _wait_for(events, "done")
    await session.close()
    asked = [str(event.fields["question"]) for event in events if event.type == "confirm"]
    return next(event.fields["summary"] for event in events if event.type == "done"), asked, planner.queries


async def test_the_person_is_told_why_before_macos_asks():
    person = Person(Consent.NOT_ASKED)
    said, asked, agent = await dark_mode_on(person)
    assert asked == ["Allow openSkydive to control System Events to turn dark mode on (macOS asks next)?"]
    assert person.order == ["macOS asks", "dark True"] and said == "Dark mode is on." and agent == []


async def test_a_permission_that_is_there_asks_nothing():
    person = Person(Consent.YES)
    assert await dark_mode_on(person) == ("Dark mode is on.", [], []) and person.order == ["dark True"]


async def test_who_skips_the_question_is_not_asked_by_macos():
    person = Person(Consent.NOT_ASKED)
    said, _, agent = await dark_mode_on(person, allow=False)
    assert (said, agent, person.order) == ("Skipped: Turn dark mode on.", [], [])


@pytest.mark.parametrize("person, order", ((Person(Consent.NO), []), (Person(Consent.NOT_ASKED, says_yes=False), ["macOS asks"])))
async def test_a_no_gives_the_request_to_the_agent_once_and_says_so(person, order):
    said, _, agent = await dark_mode_on(person)
    assert len(agent) == 1 and person.order == order
    assert said.endswith("Privacy & Security → Automation.") and "does not let openSkydive control System Events" in said


async def test_chinese_words_get_chinese_answers():
    said, _, _ = await dark_mode_on(Person(Consent.NOT_ASKED), words="打开深色模式", allow=False)
    assert said == "已跳过：打开深色模式。"
    said, _, _ = await dark_mode_on(Person(Consent.NO), words="打开深色模式")
    assert "macOS 不允许 openSkydive 控制“System Events”" in said


class Services:
    """macOS's CoreServices, as far as it says who may control what."""

    def __init__(self, *states: int, made: int = 0) -> None:
        self.states, self.asked, self.let_go = list(states), [], 0
        self.AECreateDesc = SimpleNamespace()
        self.AECreateDesc = self._function(lambda kind, name, size, target: self.asked.append(name[:size].decode()) or made)
        self.AEDeterminePermissionToAutomateTarget = self._function(
            lambda target, event_class, event, ask: self.asked.append("aloud" if ask else "quietly") or (self.states.pop(0) if len(self.states) > 1 else self.states[0]))
        self.AEDisposeDesc = self._function(lambda target: setattr(self, "let_go", self.let_go + 1))

    @staticmethod
    def _function(does):
        def function(*words):
            return does(*words)
        return function


@pytest.mark.parametrize("status, consent", ((0, Consent.YES), (-1744, Consent.NOT_ASKED), (-600, Consent.NOT_RUNNING), (-1743, Consent.NO), (-1, Consent.NO)))
def test_what_macos_answers(monkeypatch, status, consent):
    services = Services(status)
    monkeypatch.setattr(ctypes, "CDLL", lambda path: services)
    player = Automation("Player", "com.example.player")
    assert player.state() is consent and player.ask() is (status == 0)
    assert services.asked == ["com.example.player", "quietly", "com.example.player", "aloud"] and services.let_go == 2


def test_an_app_without_an_address_is_no_success(monkeypatch):
    monkeypatch.setattr(ctypes, "CDLL", lambda path: Services(0, made=-50))
    with pytest.raises(CannotDo):
        Automation("Player", "com.example.player").state()


def test_system_events_is_started_where_it_does_not_run(monkeypatch):
    started: list[tuple[str, ...]] = []
    monkeypatch.setattr(mac_automation, "asked", lambda *words: started.append(words) or "")
    monkeypatch.setattr(ctypes, "CDLL", lambda path: services)
    services = Services(-600, -600, -1744)
    assert SystemEvents().state() is Consent.NOT_ASKED
    assert started == [("/usr/bin/open", "-g", "-j", "-b", "com.apple.systemevents")]
    services = Services(0)
    assert SystemEvents().state() is Consent.YES and len(started) == 1


@pytest.mark.parametrize("dark, word", ((True, "true"), (False, "false")))
def test_dark_mode_is_set_and_read_back(monkeypatch, dark, word):
    scripts: list[tuple[str, ...]] = []
    monkeypatch.setattr(mac_automation, "asked", lambda *words: scripts.append(words) or word)
    set_mac_dark(dark)
    assert scripts[0][0] == "/usr/bin/osascript" and f"set dark mode to {word}" in scripts[0] and scripts[0].count("-e") == 4
    monkeypatch.setattr(mac_automation, "asked", lambda *words: "missing value")
    with pytest.raises(CannotDo):
        set_mac_dark(dark)


def test_only_macos_needs_the_permission():
    assert computer_system.computer_system("darwin", {}).dark_needs == SystemEvents()
    assert computer_system.computer_system("win32", {}).dark_needs is computer_system.computer_system("linux", {}).dark_needs is None
