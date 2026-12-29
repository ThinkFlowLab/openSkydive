"""A final key may leave its picture out only when the plan itself checks the screen."""
import pytest

from openskydive_bridge.authorizer import BRIDGE_ONLY_NOTE
from openskydive_bridge import driver_options, foreground
from openskydive_bridge.plan_runner import PlanRun
from openskydive_bridge.runs_commands import Apps, names

from .test_always_ask import authorizer_for
from .test_plan_runner import Calculator, plan


def test_indirect_key_options_are_refused():
    from openskydive_bridge.authorizer import SPELL_OUT_NOTE, bridge_only_note

    for code in ('app.press_key("Return", **options)', 'partial(app.press_key, "Return")',
                 'operator.methodcaller("press_key", "Return")(app)'):
        assert bridge_only_note(code) == SPELL_OUT_NOTE


class Screen(Calculator):
    fast_keys = True

    def __init__(self, *, stuck=False):
        super().__init__(stuck=stuck)
        self.fast = []
        self.after = 0

    async def act(self, title, code, *, quick=False, **kwargs):
        self.fast.append(quick)
        result = await super().act(title, code, **kwargs)
        if not self.stuck:
            self.display = str(len(self.fast))
        return result

    async def read(self, code):
        if self.fast:
            self.after += 1
        return await super().read(code)


def key(text="ctrl+s", **options):
    return dict({"kind": "key", "text": text, "title": "Press key", "window": 0,
                 "expect": {"kind": "screen_change"}}, **options)


@pytest.mark.parametrize("text", ["ctrl+s", "Return", "enter"])
async def test_checked_final_key_keeps_approval_and_reads_result(text, monkeypatch):
    monkeypatch.setattr(foreground, "shortcut_window", lambda: ("calculator", "1:2"))
    desktop = Screen()
    result = await PlanRun(desktop)(plan(key(text, risky=True)))
    assert result.complete and desktop.fast == [True]
    assert desktop.risky == [True] and result.records[0]["rechecked"]
    assert desktop.after >= 2
    [code] = [code for kind, code in desktop.log if kind == "act"]
    assert code.endswith('window=0, observe="none")')
    authorizer, _, questions = authorizer_for(confirm=True, runs_commands=lambda: Apps(others=names(["Calculator"])))
    assert await authorizer("Press key", code, risky=True, quick=True) is None
    assert len(questions) == 1
    assert await authorizer("Press key", code) == BRIDGE_ONLY_NOTE
    for bad in (code + "\n" + code, code.replace("window=0", "window=x"),
                code.replace(f'"{text}"', '"ctrl+v"')):
        assert await authorizer("Press key", bad, quick=True) == BRIDGE_ONLY_NOTE


async def test_still_fails_if_nothing_changed():
    desktop = Screen(stuck=True)
    outcome = await PlanRun(desktop, timeouts={"screen_change": 0})(plan(key()))
    assert desktop.fast == [True] and not outcome.complete
    assert outcome.records[0]["result"] == "check failed"


async def test_other_keys_unchecked_and_nonfinal_keep_observation():
    for steps in ([key("ctrl+n")], [key(expect={"kind": "none"})], [key(), key("ctrl+n")]):
        desktop = Screen()
        await PlanRun(desktop)(plan(*steps))
        assert desktop.fast and not any(desktop.fast)
    desktop = Screen()
    desktop.fast_keys = False
    await PlanRun(desktop)(plan(key()))
    assert desktop.fast == [False]


def test_opt_in_only_with_driver_support(monkeypatch):
    env = {"OPENSKYDIVE_PLAN_FAST_KEYS": "1"}
    monkeypatch.setattr(driver_options, "key_observation_supported", lambda: True)
    assert driver_options.plan_fast_keys(env, "win32")
    assert not driver_options.plan_fast_keys({}, "win32")
    assert not driver_options.plan_fast_keys(env, "linux")
    monkeypatch.setattr(driver_options, "key_observation_supported", lambda: False)
    assert not driver_options.plan_fast_keys(env, "win32")
