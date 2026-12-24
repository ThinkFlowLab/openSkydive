from openskydive_bridge.openjiuwen_shapes import Call
from openskydive_bridge.real_agent import BASELINE, CHECK_FAILED, UNREADABLE, screen, unknown_arguments
from openskydive_bridge.scope import OneApp

UNCLOSED = '{"title": "Read Notes", "code": "print(computer.list_apps())"'


async def asks(into):
    async def authorize(title, code):
        into.append((title, code))
        return None if code == 'computer.app("Mail").read()' else OneApp("Mail").refusal(code)

    return authorize


async def test_arguments_that_cannot_be_read_are_refused_without_asking():
    asked = []
    assert await screen(UNCLOSED, await asks(asked)) == UNREADABLE
    assert asked == []


async def test_an_allowed_call_runs_as_the_arguments_that_were_checked():
    asked = []
    text = '{"title": "Read Mail", "code": "computer.app(\\"Mail\\").read()"}'
    call = await screen(text, await asks(asked))
    assert isinstance(call, Call) and call.arguments == {"title": "Read Mail", "code": 'computer.app("Mail").read()'}
    assert asked == [("Read Mail", 'computer.app("Mail").read()')]


async def test_a_refused_call_gives_the_note_for_the_model():
    note = await screen({"title": "Look", "code": "computer.read()"}, await asks([]))
    assert note == OneApp("Mail").refusal("computer.read()")


async def test_a_check_that_fails_refuses_the_call():
    async def broken(title, code):
        raise OverflowError("cannot convert float infinity to integer")

    assert await screen({"title": "Type", "code": 'computer.app("Mail").type_text("hi")'}, broken) == CHECK_FAILED


async def test_an_argument_the_tool_does_not_have_is_named_with_the_ones_it_has():
    # The driver said only `Unrecognized key: "titles"`: the model took it for a broken tool, called it six times more
    # and gave up with nothing done (Linux and Windows runs 12-23).
    asked = []
    note = await screen({"titles": ["Read Mail"], "code": 'computer.app("Mail").read()'}, await asks(asked))
    assert note == unknown_arguments(["titles"]) and asked == []
    assert '"titles"' in note and "code" in note and "title" in note and "Nothing ran" in note


async def test_the_mark_that_only_the_bridge_sets_is_dropped_later_and_not_refused():
    call = await screen({"title": "t", "code": 'computer.app("Mail").read()', BASELINE: "model"}, await asks([]))
    assert isinstance(call, Call)
