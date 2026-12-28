"""Change settings of a disposable hosted runner by whole requests, and read each one back from the system itself."""

import asyncio
import os
import subprocess
import sys
import time

import pytest

from openskydive_bridge import computer_brightness, computer_media
from openskydive_bridge.computer_media import powershell
from openskydive_bridge.computer_output import for_platform
from openskydive_bridge.do_not_disturb import for_platform as do_not_disturb_for
from tests.test_local_answers import Told

pytestmark = pytest.mark.skipif(
    os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("OSD_OUTPUT_TEST_RUNNER") != "github-hosted",
    reason="requires a disposable hosted runner")

OUTPUTS = (("use my headphones", "headphones"), ("use the speakers", "speakers"), ("使用耳机", "headphones"), ("切换到扬声器", "speakers"))


def ask(words: str, settings: dict) -> Told:
    told = Told()
    told.session.use_settings(settings)
    told.session.use_dimmer(computer_brightness.for_platform(sys.platform))
    return asyncio.run(told.says(words))


def pactl(*words: str) -> str:
    return subprocess.run(["pactl", *words], capture_output=True, text=True, timeout=5, check=True).stdout.strip()


@pytest.mark.skipif(sys.platform != "linux", reason="only Linux can be given outputs")
def test_the_one_output_of_its_kind_becomes_the_default() -> None:
    before = pactl("get-default-sink")
    made = [pactl("load-module", "module-null-sink", f"sink_name=osd-{kind}", f"sink_properties=device.form_factor={factor}")
            for kind, factor in (("headphones", "headphone"), ("speakers", "speaker"))]
    try:
        for words, kind in OUTPUTS:
            told = ask(words, for_platform("linux"))
            assert told.kinds[-1] == "done" and not told.planner.queries, told.said
            assert pactl("get-default-sink") == f"osd-{kind}"
            print("Verified the default output for", words)
        made.append(pactl("load-module", "module-null-sink", "sink_name=osd-second", "sink_properties=device.form_factor=headset"))
        assert len(ask("use my headphones", for_platform("linux")).planner.queries) == 1
        assert pactl("get-default-sink") == "osd-speakers"
        print("Two headphones: the request reached the model stand-in.")
    finally:
        for module in made:
            pactl("unload-module", module)
        pactl("set-default-sink", before)


@pytest.mark.skipif(sys.platform == "linux", reason="Linux is given outputs instead")
@pytest.mark.parametrize("words, kind", OUTPUTS)
def test_an_output_that_is_not_certain_is_for_the_model(words: str, kind: str) -> None:
    settings = for_platform(sys.platform)
    certain = kind in settings and settings[kind](kind) is not None
    told = ask(words, settings)
    assert len(told.planner.queries) == int(not certain) and told.kinds[-1] == "done", told.said
    print(words, "changed and confirmed the default output" if certain else "reached the model stand-in")


DO_NOT_DISTURB = (("turn on do not disturb", "false"), ("turn off do not disturb", "true"), ("打开勿扰模式", "false"), ("关闭勿扰模式", "true"))


@pytest.mark.parametrize("words, banners", DO_NOT_DISTURB)
def test_do_not_disturb_is_gnomes_setting_or_for_the_model(words: str, banners: str) -> None:
    settings = do_not_disturb_for(sys.platform, os.environ)
    told = ask(words, settings)
    assert told.kinds[-1] == "done" and len(told.planner.queries) == int(not settings), told.said
    if settings:
        read = ["gsettings", "get", "org.gnome.desktop.notifications", "show-banners"]
        assert subprocess.run(read, capture_output=True, text=True, timeout=5, check=True).stdout.strip() == banners
    print(words, f"left the banners at {banners}" if settings else "reached the model stand-in")


@pytest.mark.parametrize("words", ("make the screen brighter", "屏幕亮度调到40"))
def test_a_machine_without_a_built_in_screen_leaves_its_brightness_to_the_model(words: str) -> None:
    started = time.monotonic()
    told = ask(words, {})
    assert len(told.planner.queries) == 1 and told.kinds[-1] == "done"
    print(words, f"reached the model stand-in after {time.monotonic() - started:.1f} s")


# A panel in place of the two WMI classes: PowerShell itself runs the scripts that openSkydive sends.
PANEL = r"""
$global:level = 50
function Get-WmiObject { param([string]$Namespace, [string]$Class)
  if ($Namespace -ne 'root\wmi') { throw 'namespace' }
  if ($Class -eq 'WmiMonitorBrightness') {
    [pscustomobject]@{ Active = $true; InstanceName = 'panel'; CurrentBrightness = [byte]$global:level; Level = [byte[]](0, 25, 50, 75, 100, 0, 0); Levels = 5 }
    [pscustomobject]@{ Active = $false; InstanceName = 'other' }
  } else {
    [pscustomobject]@{ InstanceName = 'panel' } | Add-Member -PassThru ScriptMethod WmiSetBrightness { param($timeout, $percent) if ('TAKES') { $global:level = $percent }; 0 }
  }
}
"""


@pytest.mark.skipif(sys.platform != "win32", reason="PowerShell 5.1")
def test_powershell_runs_the_brightness_scripts(monkeypatch: pytest.MonkeyPatch) -> None:
    def with_panel(takes: str) -> None:
        for module in (computer_media, computer_brightness):
            monkeypatch.setattr(module, "powershell", lambda script: powershell(PANEL.replace("TAKES", takes) + script))

    with_panel("yes")
    started = time.monotonic()
    told = ask("make the screen brighter", {})
    assert told.said == ["The screen brightness is at 75%."] and not told.planner.queries
    print(told.said, f"after {time.monotonic() - started:.1f} s with a simulated panel")
    with_panel("")
    dimming, started = computer_brightness.for_platform("win32")("up"), time.monotonic()
    with pytest.raises(TimeoutError):
        dimming.change(lambda: True)
    print(f"A simulated panel that ignores the change is told as unsure after {time.monotonic() - started:.1f} s")
