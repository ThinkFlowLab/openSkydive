"""How live_text.py judges a text command in a real editor."""

from dataclasses import replace

import pytest

from openskydive_bridge import commands
from openskydive_bridge.instant import match
from tests.live_text import SENT, TERMINAL_WORDS, WORD, Came, Step, faults, questions_due, steps_for

COPY = Step("copy that", "复制", WORD, WORD)
GOOD = Came("done", SENT["en"], 0, 0)


@pytest.mark.parametrize("language", sorted(SENT))
def test_every_text_command_is_tried_in_both_languages(language):
    tried = {intent.action for step in steps_for("darwin") if (intent := match(step.words(language)))}
    assert tried == {command.action for command in commands.text.COMMANDS}
    assert match(TERMINAL_WORDS[language]).action == "copy"


def test_a_command_that_did_what_it_says_has_no_fault():
    assert faults(COPY, "en", "darwin", GOOD, WORD, WORD) == []


@pytest.mark.parametrize("came, clipboard, file, said", (
    (replace(GOOD, model_calls=1), WORD, WORD, "1 model calls"), (replace(GOOD, asked=1), WORD, WORD, "1 questions"),
    (replace(GOOD, ending="failed"), WORD, WORD, "ended with failed"), (replace(GOOD, said="Done."), WORD, WORD, "Done."),
    (GOOD, "before", WORD, "the clipboard has 'before'"), (GOOD, WORD, "", "the file has ''"),
))
def test_what_went_wrong_is_said(came, clipboard, file, said):
    fault, = faults(COPY, "en", "darwin", came, clipboard, file)
    assert said in fault


@pytest.mark.parametrize("words, platform, due", (("copy that", "win32", 1), ("copy that", "linux", 0), ("save", "darwin", 1), ("save", "win32", 1), ("new line", "win32", 0)))
def test_when_a_question_is_due(words, platform, due):
    assert questions_due(next(step for step in steps_for(platform) if step.en == words), platform) == due
