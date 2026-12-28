"""Change settings of a disposable hosted runner by whole requests, and read each one back from the system itself."""

import asyncio
import os
import subprocess
import sys

import pytest

from openskydive_bridge.computer_output import for_platform
from tests.test_local_answers import Told

pytestmark = pytest.mark.skipif(
    os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("OSD_OUTPUT_TEST_RUNNER") != "github-hosted",
    reason="requires a disposable hosted runner")

OUTPUTS = (("use my headphones", "headphones"), ("use the speakers", "speakers"), ("使用耳机", "headphones"), ("切换到扬声器", "speakers"))


def ask(words: str, settings: dict) -> Told:
    told = Told()
    told.session.use_settings(settings)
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
