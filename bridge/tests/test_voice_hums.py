"""A hum before a yes or a request (voice_hums.py)."""

import pytest

from openskydive_bridge.live_port import LiveEvent
from openskydive_bridge.voice_hums import HUMS, is_hum

from .test_live_voice_answer import asking, ear
from .test_live_voice import ear as said_as
from .test_local_words import FakeSpotter
from .test_voice_second_half import NOTES, alone_after


@pytest.mark.parametrize("text", [*sorted(HUMS), "嗯。", "Mm-hmm.", "Um…", "Uh,"])
def test_a_sound_that_says_nothing(text):
    assert is_hum(text)


@pytest.mark.parametrize("text", ["", "mm-mm", "uh-uh", "mm", "嗯？", "hm?", "嗯嗯", "唔", "哎", "啊", "欸", "um no", "嗯不", "不", "no", "wait"])
def test_what_may_mean_no_wait_stop_or_what_is_no_hum(text):
    assert not is_hum(text)


@pytest.mark.parametrize("kind", ["unclear", "chat", ""])
@pytest.mark.parametrize("hum", ["嗯", "Mm-hmm.", "um", "呃"])
async def test_a_request_after_a_hum_goes_alone_and_a_yes_after_it_counts(hum, kind):
    assert await alone_after(hum, kind) == [NOTES]
    app = await asking()
    for words, call in ((hum, said_as(kind, hum) if kind else None), ("可以", ear(True, "可以"))):
        app.live._spotter = FakeSpotter(words)
        await app.speak()
        await app.backend.says(LiveEvent("heard", text=words), *([call] if call else []), LiveEvent("turn_done"))
    assert [event.fields["allow"] for event in app.of("voice_answer")] == [True]
    await app.session.close()


async def test_a_no_that_only_this_computer_heard_beside_a_hum_is_kept():
    assert await alone_after("um", "unclear", here="UM NO") == ["um, " + NOTES]
