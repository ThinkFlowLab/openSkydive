"""The bridge's first look: the window a task is about, read before the first model call and given with the request
(first_look.py), so the model does not spend its first call on a read it would make anyway."""

import json
from types import SimpleNamespace

import pytest

from openskydive_bridge import driver_patches
from openskydive_bridge.first_look import choose_app, exchange, look_code, running_apps
from openskydive_bridge.preamble import with_preamble
from openskydive_bridge.restart import with_apps


@pytest.fixture(autouse=True)
def _a_driver_without_a_read_limit(monkeypatch):
    """Whatever driver is installed: on Windows the patched one (0072) adds ``_read_within`` to the first look's call."""
    monkeypatch.setattr(driver_patches, "offers_read_within", lambda: False)


def act(text):
    """A request as the session sends it in Act mode: the preamble names the request's language (#292)."""
    return with_preamble("act", text, text)

LISTING = "'Google Chrome for Testing' 1 window(s)\n'xdg-desktop-portal-gtk' 0 window(s)"


def test_the_listing_is_read_back_as_names_and_window_counts():
    assert running_apps(LISTING) == [("Google Chrome for Testing", 1, ()), ("xdg-desktop-portal-gtk", 0, ())]
    assert running_apps("'it\\'s' 2 window(s)\nnot a line\n'(more apps not shown)") == [("it's", 2, ())]


def test_the_listing_gives_each_app_s_other_names():
    listing = "'计算器' 1 window(s), also 'Calculator'\n'备忘录' 0 window(s), also 'Notes', 'Notes Helper'"
    assert running_apps(listing) == [("计算器", 1, ("Calculator",)), ("备忘录", 0, ("Notes", "Notes Helper"))]


def test_an_app_is_named_by_any_of_its_names_and_read_by_the_one_it_is_listed_under():
    apps = [("计算器", 1, ("Calculator",)), ("备忘录", 1, ("Notes",))]
    assert choose_app(apps, "Open Calculator and add 2") == "计算器"
    assert choose_app(apps, "在计算器里算 2+2") == "计算器"
    assert choose_app(apps, "Copy from Notes into 计算器") is None  # two apps named


def test_only_the_one_app_the_request_names_is_looked_at():
    apps = [("Calculator", 1), ("Google Chrome", 2), ("Notes", 1), ("Mail", 0)]
    assert choose_app(apps, "In Notes, add a line") == "Notes"
    assert choose_app(apps, "在Notes里加一行") == "Notes"  # no space next to Chinese
    assert choose_app(apps, "Open the notebook") is None  # a word inside another word names nothing
    assert choose_app(apps, "Write my notes in the mail") is None  # named as the name is written, not as a word
    assert choose_app(apps, "Copy from Notes into Calculator") is None  # two named: the model chooses
    assert choose_app(apps, "Reply in Mail") is None  # no window to read
    assert choose_app([("Mail", 1)], "打开计算器") is None  # the only window, but not what the request is about


def test_each_look_is_its_own_call():
    from openskydive_bridge.first_look import exchange

    (one, reply), (two, _) = exchange("c", "t", "x"), exchange("c", "t", "x")
    assert one["id"] != two["id"] and reply["tool_call_id"] == one["id"]
    assert one["id"].isalnum() and len(one["id"]) == 9  # the strictest providers' id rule (nine letters or digits)


def test_the_longest_name_a_request_names_is_the_app_it_means():
    apps = [("Google Chrome", 1), ("Google Chrome for Testing", 1)]
    assert choose_app(apps, "In the form in the Google Chrome for Testing window") == "Google Chrome for Testing"


def test_the_start_of_an_app_s_name_names_it_when_no_other_app_shares_it():
    apps = [("Google Chrome for Testing", 1), ("Safari浏览器", 1), ("计算器", 1), ("Microsoft Word", 1)]
    assert choose_app(apps, "In the form in the Google Chrome window, type Ada") == "Google Chrome for Testing"
    assert choose_app(apps, "用 Safari 打开 example.com") == "Safari浏览器"
    assert choose_app(apps, "Open Chrome") is None  # not the start of the name
    assert choose_app(apps, "Testing the form") is None
    assert choose_app(apps + [("Microsoft Edge", 1)], "In Microsoft, open the file") is None  # two apps start so
    assert choose_app(apps + [("Microsoft Edge", 1)], "In Microsoft Word, add a line") == "Microsoft Word"
    # The app whose whole name is said wins over one that only starts with it.
    assert choose_app([("Google Chrome", 1), ("Google Chrome for Testing", 1)], "In Google Chrome, reload") == "Google Chrome"


def test_the_end_of_an_app_s_name_names_it_when_its_program_is_called_so_too():
    """People say Edge, Word and Chrome. Windows lists "Microsoft Edge" with its program's name beside it (msedge)."""
    edge, word = ("Microsoft Edge", 1, ("msedge",)), ("Microsoft Word", 2, ("WINWORD",))
    assert choose_app([edge, word], "用 Edge 打开 example.com") == "Microsoft Edge"
    assert choose_app([edge, word], "Add a line in Word") == "Microsoft Word"
    assert choose_app([("Google Chrome", 1, ("chrome",))], "In Chrome, reload") == "Google Chrome"
    assert choose_app([edge, word], "Copy from Edge into Word") is None  # two named
    assert choose_app([edge, ("Edge Notes", 1, ())], "Open Edge") is None  # one's end, another's start
    assert choose_app([edge, word], "Move it to the edge, in one word") is None  # words, not the names as written
    assert choose_app([edge], "Edge cases need a test") is None  # a word at a sentence's start
    assert choose_app([edge], "In Edges, look") is None


@pytest.mark.parametrize("request_", [
    "Find reviews of the Edge of Tomorrow film", "Find reviews of the Edge Of Tomorrow film",
    "Search for Edge 2 on the shop's page", "Find the lyrics of Cutting Edge, please", "搜索 Cutting Edge 的影评",
    "Look up Word Perfect's history", "Reply to Bob about the Word of the day",
    "Look up tickets for Galaxy's Edge", "Galaxy’s Edge tickets", "find iPhone Edge", "Cutting-Edge", "read Edge-of-Tomorrow"])
def test_the_end_of_an_app_s_name_inside_a_longer_name_or_phrase_reads_no_app(request_):
    """The words are about something else, so the window's text must not go to the model provider."""
    apps = [("Microsoft Edge", 1, ("msedge",)), ("Microsoft Word", 1, ("WINWORD",))]
    assert choose_app(apps, request_) is None


@pytest.mark.parametrize("request_", ["Open Edge", "Open Edge.\nThen search for shoes", "In Edge, reload", "用 Edge 打开 example.com",
                                      "打开Edge搜索手机", "Reload the page in Edge", "Copy it.\n- Open Edge"])
def test_the_end_of_an_app_s_name_on_its_own_still_names_it(request_):
    assert choose_app([("Microsoft Edge", 1, ("msedge",))], request_) == "Microsoft Edge"


def test_the_end_of_another_of_its_names_names_it_the_same_way():
    """Windows may list the program (chrome) and have the Start menu's name beside it (driver patch 0011)."""
    chrome, edge = ("chrome", 1, ("Google Chrome",)), ("msedge", 1, ("Microsoft Edge",))
    assert choose_app([chrome, edge], "In Chrome, reload") == "chrome"
    assert choose_app([chrome, edge], "打开 Google 浏览器，搜索手机的价格") == "chrome"
    assert choose_app([chrome, edge], "用 Edge 打开 example.com") == "msedge"
    assert choose_app([chrome, edge], "Copy from Edge into Chrome") is None  # two named
    assert choose_app([edge], "Move it to the edge") is None  # a word, not the name as written


@pytest.mark.parametrize("request_, app", [
    ("Clean up my Desktop", ("Telegram Desktop", 1, ("Telegram",))),  # the program is not called Desktop
    ("In My view this is fine", ("Find My", 1, ("FindMy",))),  # the program has the whole name, not its end
    ("Open the Terminal", ("Windows Terminal", 1, ("WindowsTerminal",))),
    ("Open Edge", ("Microsoft Edge", 1, ())),  # nothing but the name itself says so
    # Linux lists the program's name, and the desktop's beside it: a lower-case word is a word, not that program.
    ("Upload my photos to the shared folder", ("gnome-photos", 1, ("Photos",))),
    ("What will the weather be tomorrow?", ("gnome-weather", 1, ("Weather",))),
    ("Call Bob -weather permitting", ("gnome-weather", 1, ("Weather",))),
    ("Cut this clip in the video editor", ("gnome-text-editor", 1, ("Text Editor",))),
    ("clean up my desktop", ("org.telegram.desktop", 1, ("Telegram Desktop",))),
    ("Open the VLC Player", ("Media Player", 1, ("Microsoft.Media.Player",))),  # the end of an ID, not of a name
    ("Open the Player", ("Windows Media Player", 1, ("MediaPlayer",))),  # the program has a word before it too
])
def test_the_end_of_an_app_s_name_alone_names_no_app(request_, app):
    assert choose_app([app], request_) is None


def test_openskydive_itself_is_never_looked_at():
    assert choose_app([("openSkydive", 1), ("openSkydive Duplex", 1)], "show openSkydive and openSkydive Duplex") is None


def test_the_look_is_a_whole_tree_read_the_driver_shows_itself():
    assert look_code('Google "Chrome"') == 'app = computer.app("Google \\"Chrome\\"")\napp.read(view="tree", full=True)'
    assert "print" not in look_code("Notes")


def test_an_app_s_name_stays_as_it_is_listed():
    """The model copies the name from this code into its plan; there, a name in escapes finds no app."""
    assert look_code("计算器") == 'app = computer.app("计算器")\napp.read(view="tree", full=True)'


@pytest.mark.parametrize("text, app", [("在计算器里算 12 乘 7", "Calculator"), ("计算器：12 乘 7", "Calculator"),
                                       ("In Notes, add a line", "Notes")])
async def test_the_look_names_the_app_from_the_user_s_own_words_in_any_language(text, app):
    """#292's preamble names the request's language and #291 may put a calculation hint first: the look takes the
    user's words from the authorizer (session.py), never from the request's text."""
    toolkit = Toolkit(listing="'Calculator' 1 window(s), also '计算器'\n'Notes' 1 window(s)")
    asked = []
    agent = agent_with(toolkit, [])
    hint = "Calculation hint: 12×7.\n\n"  # anything the session may put before the preamble
    await agent.run(hint + act(text), "c", lambda kind, data: None, authorizing(asked, words=text))
    assert asked == [(f"Read {app}", look_code(app))]


async def test_no_look_without_the_user_s_own_words():
    """A run with no words of the user's (a driven task, or an authorizer that carries none) takes no look."""
    for authorize in (authorizing([]), authorizing([], words="   ")):
        toolkit = Toolkit()
        agent = agent_with(toolkit, [])
        await agent.run(act("In Notes, add a line"), "c", lambda kind, data: None, authorize)
        assert toolkit.calls == [] and agent.given is None


class Toolkit:
    """The default agent's toolkit: what a computer_use call gives back, and the listing the bridge makes."""

    def __init__(self, read="Window 0: \"Form\", App: \"Google Chrome\".\nTree: full\n0 text field Name",
                 listing="'Google Chrome' 1 window(s)\n'Notes' 1 window(s)"):
        self.read, self.listing = read, listing
        self.calls = []
        self.connection = SimpleNamespace(call=self.connection_call)

    async def call(self, name, inputs):
        self.calls.append(inputs)
        return SimpleNamespace(success=True, data={"content": self.read}, error=None)

    async def connection_call(self, name, inputs):
        return SimpleNamespace(isError=False, content=[SimpleNamespace(type="text", text=self.listing)])


def agent_with(toolkit, sent, looks=True):
    from openskydive_bridge.real_agent import RealAgent

    class Agent:
        async def invoke(self, inputs):
            sent.append(inputs["query"])
            agent.read_when_asked = agent.ledger.current({("s", "google chrome")})
            agent.given = agent.took_first_look()  # what the agent's first-look rail gives at its first model call
            return {"output": "done"}

    agent = RealAgent({})
    agent._refresh_apps(toolkit)
    agent._agent = Agent()
    agent._offers_look = looks
    return agent


def authorizing(asked, refuse=None, words=""):
    """The run's authorizer: it asks about each call, and carries the user's own words (``asked_for``, session.py)."""
    async def authorize(title, code):
        asked.append((title, code))
        return refuse

    async def may_look(code):
        return None

    authorize.may_look = may_look
    authorize.asked_for = words
    return authorize


async def run_asked(agent, text, asked, refuse=None):
    """A run of ``text`` as the session starts one: the request with its preamble, the words on the authorizer."""
    return await agent.run(act(text), "c", lambda kind, data: None, authorizing(asked, refuse, text))


async def test_the_app_the_request_names_is_read_first_through_the_model_s_own_checks():
    toolkit, sent, asked = Toolkit(), [], []
    agent = agent_with(toolkit, sent)
    await run_asked(agent, "In the Google Chrome window, fill the form", asked)
    code = look_code("Google Chrome")
    assert asked == [("Read Google Chrome", code)]  # asked as the model's own call would be
    assert toolkit.calls == [{"title": "Read Google Chrome", "code": code}]
    # The request carries no window text: the look is given as the model's own call and its reply.
    assert sent == [with_apps(act("In the Google Chrome window, fill the form"), toolkit.listing)]
    call, reply = agent.given
    assert call["name"] == "computer_use" and json.loads(call["arguments"]) == {"title": "Read Google Chrome", "code": code}
    assert reply == {"tool_call_id": call["id"], "content": toolkit.read}
    assert agent.read_when_asked  # when the model is asked, the look's element numbers are its own, as for its own read
    assert agent.took_first_look() is None  # given once


async def test_no_look_when_the_request_names_no_app_or_the_agent_cannot_give_one():
    for request, looks in (("fill the form", True), ("In Google Chrome, fill the form", False)):
        toolkit, sent, asked = Toolkit(), [], []
        agent = agent_with(toolkit, sent, looks)
        await run_asked(agent, request, asked)
        assert (asked, toolkit.calls, agent.given) == ([], [], None)


async def test_a_refused_look_gives_nothing_and_a_failed_one_is_given_as_the_failure_it_was():
    toolkit, sent, asked = Toolkit(), [], []
    agent = agent_with(toolkit, sent)
    await run_asked(agent, "In Notes, add a line", asked, "Not run: Private mode shares only Calculator")
    assert asked and toolkit.calls == [] and agent.given is None

    toolkit = Toolkit()

    async def failing(name, inputs):
        toolkit.calls.append(inputs)
        return SimpleNamespace(success=False, data={"content": "ComputerUseError: no window"}, error="no window")

    toolkit.call = failing
    agent = agent_with(toolkit, [])
    await run_asked(agent, "In Notes, add a line", [])
    assert agent.given[1]["content"] == "ComputerUseError: no window"  # with the toolkit's notes, as its own read


async def test_a_look_that_read_nothing_is_not_given():
    toolkit = Toolkit(read="")
    agent = agent_with(toolkit, [])
    await run_asked(agent, "In Notes, add a line", [])
    assert toolkit.calls and agent.given is None  # an empty tool reply is refused by some providers


async def test_the_first_look_rail_puts_the_look_after_the_request_once():
    pytest.importorskip("openjiuwen")
    from openjiuwen.core.foundation.llm.schema.message import UserMessage

    from openskydive_bridge.first_look import exchange
    from openskydive_bridge.jiuwen_rails import FirstLookRail

    class Context:
        def __init__(self):
            self.messages = [UserMessage(content="In Notes, add a line")]

        def get_messages(self):
            return self.messages

        def set_messages(self, messages):
            self.messages = messages

    looks = [exchange(look_code("Notes"), "Read Notes", "Tree: full\n0 text area")]
    rail = FirstLookRail(lambda: looks.pop() if looks else None)
    await rail.before_model_call(SimpleNamespace(context=None))
    assert looks  # nothing to give it to: the look waits for the call that has a request
    ctx = SimpleNamespace(context=Context())
    await rail.before_model_call(ctx)
    await rail.before_model_call(ctx)
    user, call, reply = ctx.context.messages
    assert call.role == "assistant" and call.tool_calls[0].name == "computer_use"
    assert reply.role == "tool" and reply.tool_call_id == call.tool_calls[0].id and reply.content.endswith("text area")


@pytest.mark.parametrize("request_", ["Find the cheapest flight to Paris", "Signal me when the download finishes",
                                      "Numbers in column B look wrong", "Time to tidy up the desktop",
                                      "Done. Signal me later", "Please do this:\nNumbers in column B look wrong",
                                      "To do:\n- Signal me at noon", "Things I need to do today: buy milk",
                                      "Pages 3-5 of the PDF need a summary", "“Find the report,” she said",
                                      "(Find the file first)"])
def test_a_word_that_is_also_an_app_s_name_or_its_first_word_reads_no_app(request_):
    """A capitalised word starting a sentence, a line or a bullet is a word: no window of an app the request did not
    mean is read and sent to the model."""
    apps = [("Find My", 1, ()), ("Signal", 1, ()), ("Numbers", 1, ()), ("Time Machine", 1, ()), ("Things", 1, ()),
            ("Pages", 1, ())]
    assert choose_app(apps, request_) is None


@pytest.mark.parametrize("request_, app", [("Numbers: add a row", "Numbers"), ("Open Signal and reply", "Signal"),
                                           ("Notes, add a line", "Notes"), ("In Find My, where is my phone?", "Find My"),
                                           ("Open Telegram and reply", "Telegram Desktop")])
def test_an_app_named_at_a_sentence_start_or_inside_it_is_still_read(request_, app):
    apps = [("Find My", 1, ()), ("Signal", 1, ()), ("Numbers", 1, ()), ("Notes", 1, ()), ("Telegram Desktop", 1, ())]
    assert choose_app(apps, request_) == app


def test_the_look_s_call_gives_its_code_before_its_title():
    """The model writes its next call like the one it sees: with the title first, it sent its plan to computer_use more
    often."""
    call, _ = exchange("app.read()", "Read Notes", "content")
    assert list(json.loads(call["arguments"])) == ["code", "title"]


OLD_NUMBERS = "numbers from before this message are no longer current"


async def test_a_next_task_is_told_that_the_last_one_s_element_numbers_are_old_and_no_window_is_read_for_it(monkeypatch):
    """(Windows 12-25) "Now add 5" after a sum: the model wrote a plan with the last task's numbers, though the driver had
    begun a new session. The plan was refused, rightly. It is told now, with no window's text."""
    monkeypatch.setattr("openskydive_bridge.real_agent.sys.platform", "win32")
    asked, sent, toolkit = [], [], Toolkit()
    agent = agent_with(toolkit, sent)
    await run_asked(agent, "Fill the form in Google Chrome", asked)
    agent.ledger.renew()  # the task's end reset the worker
    looks = len(asked)
    await run_asked(agent, "Now add 5", asked)
    assert OLD_NUMBERS not in sent[0] and sent[1].count(OLD_NUMBERS) == 1
    assert sent[1].endswith("Now add 5")  # the language rule stays right before the request
    assert len(asked) == looks and "text field" not in sent[1]  # nothing more was read or sent
    assert agent.ledger.stale('computer.app("Google Chrome").element(0).click()')  # and the check stays


PICTURE = "Window 0: \"Sum\", App: \"Calculator\"; computer.app('application:3b53').read(window=0).\nTree: not requested"


@pytest.mark.parametrize("seen", (PICTURE, "[app=11 'Calculator' (running) · 1 window 'Sum']"))
async def test_a_task_after_one_that_saw_only_pictures_or_the_app_list_is_told_too(monkeypatch, seen):
    """(Windows 12-26, 3 of 8 tasks) The last task had no tree, only pictures and lists: nothing was said, and the next one
    began with computer.app(11), app(12) or window=2. The note had also named element numbers only."""
    monkeypatch.setattr("openskydive_bridge.real_agent.sys.platform", "win32")
    asked, sent = [], []
    agent = agent_with(Toolkit(), sent)
    await run_asked(agent, "Add 5 and 6", asked)
    agent.ledger.given("app = computer.app(11)\nprint(app.read(view='image').text)", seen)
    agent.ledger.renew()
    await run_asked(agent, "Now add 5", asked)
    assert OLD_NUMBERS not in sent[0] and sent[1].count(OLD_NUMBERS) == 1
    note = sent[1].split("\n\n")[0]
    assert "computer.app(3)" in note and "window=2" in note and "element(5)" in note and "by its name" in note


async def test_a_message_within_the_same_driver_session_is_not_told_that_its_numbers_are_old(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.real_agent.sys.platform", "win32")
    asked, sent = [], []
    agent = agent_with(Toolkit(), sent)
    agent.ledger.given("x", PICTURE)
    await run_asked(agent, "Add 5 and 6", asked)
    agent.ledger.given("x", PICTURE)
    await run_asked(agent, "and 7", asked)
    assert OLD_NUMBERS not in sent[0] + sent[1]


async def test_a_first_look_that_failed_leaves_the_old_numbers_told(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.real_agent.sys.platform", "win32")
    asked, sent, toolkit = [], [], Toolkit()
    agent = agent_with(toolkit, sent)
    await run_asked(agent, "Fill the form in Google Chrome", asked)
    agent.ledger.renew()

    async def failing(name, inputs):
        error = "ComputerUseError: window not ready. Running application: application:3b53"
        return SimpleNamespace(success=False, data={"content": error}, error=error)

    toolkit.call = failing
    agent._refresh_apps(toolkit)
    await run_asked(agent, "Fill the form in Google Chrome", asked)
    assert sent[1].count(OLD_NUMBERS) == 1


async def test_macos_keeps_its_request_as_it_was(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.real_agent.sys.platform", "darwin")
    asked, sent = [], []
    agent = agent_with(Toolkit(), sent)
    await run_asked(agent, "Fill the form in Google Chrome", asked)
    agent.ledger.renew()
    await run_asked(agent, "Now add 5", asked)
    assert OLD_NUMBERS not in sent[1]


async def test_a_task_whose_window_was_just_read_is_not_told_that_numbers_are_old(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.real_agent.sys.platform", "win32")
    asked, sent = [], []
    agent = agent_with(Toolkit(), sent)
    for _ in range(2):
        await run_asked(agent, "Fill the form in Google Chrome", asked)
        agent.ledger.renew()
    assert agent.given and OLD_NUMBERS not in sent[1]


async def test_another_conversation_is_not_told_of_numbers_it_never_had(monkeypatch):
    monkeypatch.setattr("openskydive_bridge.real_agent.sys.platform", "win32")
    asked, sent = [], []
    agent = agent_with(Toolkit(), sent)
    await run_asked(agent, "Fill the form in Google Chrome", asked)
    agent.ledger.renew()
    await agent.run(act("Now add 5"), "another", lambda kind, data: None, authorizing(asked, None, "Now add 5"))
    assert OLD_NUMBERS not in sent[1]


async def test_the_default_browser_s_name_goes_to_the_model_with_the_request(monkeypatch):
    sent = []
    agent = agent_with(Toolkit(), sent)
    monkeypatch.setattr(agent._refresher, "default_browser", lambda: "Microsoft Edge")
    await run_asked(agent, "Open the browser", [])
    assert sent[0].count("Microsoft Edge") == 1 and sent[0].endswith("Open the browser")
