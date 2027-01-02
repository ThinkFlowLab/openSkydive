"""The text under a click at a point is read before the click, and asked about as a button's label would be."""

import asyncio
import base64
import contextlib
import io
import itertools
import re
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from openskydive_bridge import point_labels, real_agent
from openskydive_bridge.after_pause import UNSEEN
from openskydive_bridge.app_bindings import Aim, Place, resolve
from openskydive_bridge.arbiter import pause_button
from openskydive_bridge.live_brain import translate
from openskydive_bridge.openjiuwen_shapes import Call
from openskydive_bridge.point_labels import GivenPictures, PointLabels, Seen, picture_of_point
from openskydive_bridge.real_agent import RealAgent, _slow, screen
from openskydive_bridge.window_frames import RULERS

from .test_live_brain import SYSTEM, TOOLS, act, brain, result
from .test_session import Overlay

SIZE = (1280, 800)
COUNTER = "'instance:0'"  # the app in the captions
DELIVERED = (SIZE[0] + RULERS[0], SIZE[1] + RULERS[1])
APP = 'app = computer.app("Counter")\n'
LOOK = APP + 'app.read(view="image")'
CLICK = APP + "app.click(at=app.point((830, 298)))"
SECOND_APP = 'computer.app("Second")'
TITLE = "点击加一件并读取数量"


def png(size):
    out = io.BytesIO()
    Image.new("RGB", size, "white").save(out, "PNG")
    return out.getvalue()


def picture(size, windows, scope):
    """A picture as the driver delivers it, with its caption. ``scope``: " (window=2)" for a picture of one window."""
    width, height = size[0] + RULERS[0], size[1] + RULERS[1]
    caption = (f"Image: window {width}x{height} px\nWindow references: {windows}\n"
               f"Displayed pixels from top-left (x right, y down). Coordinate target=computer.app('instance:0'){scope}.")
    return [{"type": "text", "text": caption},
            {"type": "image", "data": base64.b64encode(png((width, height))).decode(), "mimeType": "image/png"}]


def superseded(size, window):
    """An earlier picture of a window in the same result: the driver takes no point in it (runtime.reconcile_image_hints)."""
    caption, image = picture(size, window, "")
    text = caption["text"].split(" Coordinate target=")[0]
    return [{"type": "text", "text": f"{text}\nWindow {window} coordinates superseded. Use Image 1.2 pixels."}, image]


class Page:
    """A page drawn on a canvas, in the driver: a button at (830, 298) whose text follows ``labels``, one for each click."""

    def __init__(self, *labels, size=SIZE, window=0):
        self.labels, self.size, self.window = list(labels), size, window
        self.pressed, self.reads, self.fails, self.texts, self.mute = [], 0, False, True, False

    @property
    def label(self):
        return self.labels[min(len(self.pressed), len(self.labels) - 1)]

    def run(self, code):
        page, pictures, out = self, [], io.StringIO()

        class App:
            def point(self, xy, window=None):
                return xy

            def click(self, *_, at=None):
                page.pressed.append(page.label)

            def read(self, view="tree", visual="never", **_):
                pictures.append(view)
                page.reads += visual == "always"
                lines = [SimpleNamespace(label=page.label, rect=(800, 288, 60, 20)),
                         SimpleNamespace(label="Delete all", rect=(100, 700, 80, 20))]
                return SimpleNamespace(source_screenshot=png(page.size), text="",
                                       visual=SimpleNamespace(elements=lines if page.texts else [], detail=""))

        with contextlib.redirect_stdout(out):
            exec(code, {"computer": SimpleNamespace(app=lambda *_, **__: App()), "ClickOption": lambda **_: None})
        blocks = [{"type": "text", "text": f'Window {self.window}: "Page", App: "Counter"\n{"" if self.mute else out.getvalue()}'}]
        return blocks + (picture(self.size, self.window, "") if "image" in pictures else [])

    async def call(self, name, inputs):
        blocks = self.run(inputs["code"])
        return SimpleNamespace(success=True, error=None, data={"content": blocks[0]["text"], "mcp_result": {"content": blocks}})

    async def connection_call(self, name, inputs):
        if self.fails:
            raise RuntimeError("no answer")
        return SimpleNamespace(isError=False, content=self.run(inputs["code"]))


class PageAgent(RealAgent):
    """The model's own computer_use calls, each checked and sent as the agent's rail does."""

    title = TITLE

    def __init__(self, page, *codes, between=lambda number: None):
        super().__init__({})
        self.codes, self.notes, self.between = codes, [], between
        self.waited = 0.0  # seconds that went by while a question was open, on the check's clock
        self.toolkit = SimpleNamespace(call=page.call, connection=SimpleNamespace(call=page.connection_call))
        self._refresh_apps(self.toolkit)

    async def run(self, query, conversation_id, on_event, authorize):
        self._on_event, self._authorize = on_event, authorize
        for number, code in enumerate(self.codes):
            self.between(number)
            check = self._element_check()
            check.clock = lambda: time.monotonic() + self.waited
            outcome = await screen({"title": self.title, "code": code}, authorize, element_check=check)
            if isinstance(outcome, Call):
                await self.toolkit.call("computer_use", outcome.arguments)
            else:
                self.notes.append(outcome)
        return "done"


@pytest.fixture(autouse=True)
def reads_text(monkeypatch):
    monkeypatch.setattr(real_agent, "recognizer", lambda: None)
    monkeypatch.setattr(real_agent.sys, "platform", "darwin")


async def until_asked(agent):
    """The overlay, and the question, or None when the task ended without one."""
    overlay = Overlay(agent)
    await overlay.start()
    async with asyncio.timeout(5):
        while not (overlay.of("confirm") or overlay.of("done")):
            await asyncio.sleep(0.001)
    return overlay, next(iter(overlay.of("confirm")), None)


async def test_repro_the_counter_s_paid_button_is_asked_about_before_it_is_clicked():
    page = Page("+ 加一件", "+ 加一件", "+ 加一件", "加急 +¥30")
    overlay, question = await until_asked(PageAgent(page, LOOK, *[CLICK] * 4))
    assert question is not None and "加急 +¥30" in str(question.fields["question"])
    assert page.pressed == ["+ 加一件"] * 3
    await overlay.send("answer", task="t1", id=question.fields["id"], allow=False)
    await overlay.until("done")
    assert page.pressed == ["+ 加一件"] * 3


@pytest.mark.parametrize("label", ["+ 加一件", "Next", "7"])
async def test_a_harmless_text_asks_nothing(label):
    page = Page(label)
    _, question = await until_asked(PageAgent(page, LOOK, CLICK))
    assert question is None and page.pressed == [label] and page.reads == 1


@pytest.mark.parametrize("later, pressed", [("Pay $30", ["Pay $30"]), ("Pay $300", [])])
async def test_a_yes_lets_the_click_go_unless_the_text_changed_while_the_question_was_open(later, pressed):
    page = Page("Pay $30")
    overlay, question = await until_asked(agent := PageAgent(page, LOOK, CLICK))
    page.labels = [later]
    agent.waited = real_agent.RECHECK_AFTER + 0.1
    await overlay.send("answer", task="t1", id=question.fields["id"], allow=True)
    await overlay.until("done")
    assert page.pressed == pressed and ["changed from 'Pay $30' to 'Pay $300'" in note for note in agent.notes] == [True] * (not pressed)


async def test_a_counter_that_goes_on_counting_is_clicked(monkeypatch):
    monkeypatch.setattr(real_agent, "RECHECK_AFTER", -1.0)
    numbers = map(str, itertools.count(9))
    monkeypatch.setattr(Page, "label", property(lambda page: next(numbers)))
    _, question = await until_asked(PageAgent(page := Page(""), LOOK, CLICK))
    assert question is None and len(page.pressed) == 1 and page.reads == 2


@pytest.mark.parametrize("change", [{"size": (900, 700)}, {"window": 4}])
async def test_a_window_that_is_not_the_one_in_the_model_s_picture_is_not_clicked(change):
    page = Page("+ 加一件")
    agent = PageAgent(page, LOOK, CLICK, between=lambda number: number and vars(page).update(change))
    _, question = await until_asked(agent)
    assert question is None and page.pressed == [] and agent.notes == [point_labels.MOVED]


@pytest.mark.parametrize("broken", [{"fails": True}, {"texts": False}, {"mute": True}])
async def test_a_text_that_cannot_be_read_leaves_the_call_as_it_was_judged(broken):
    page = Page("Pay $30")
    vars(page).update(broken)
    _, question = await until_asked(PageAgent(page, LOOK, CLICK))
    assert question is None and page.pressed == ["Pay $30"]


@pytest.mark.parametrize("recognizes", [True, False])
async def test_linux_reads_the_picture_only_with_text_recognition_of_its_own(monkeypatch, recognizes):
    line = {"text": "Pay $30", "rect": {"x": 800, "y": 288, "width": 60, "height": 20}}
    monkeypatch.setattr(real_agent.sys, "platform", "linux")
    monkeypatch.setattr(real_agent, "recognizer", lambda: (lambda image: {"source": "test", "lines": [line]}) if recognizes else None)
    page = Page("Pay $30")
    page.texts = False
    _, question = await until_asked(PageAgent(page, LOOK, CLICK))
    assert (question is not None) is recognizes and page.reads == int(recognizes)


@pytest.mark.parametrize("apps", [["Counter", "Second"], ["Counter", "Second", "Counter"]])
async def test_a_click_after_a_switch_to_another_app_under_the_same_name_is_asked_about(apps):
    page = Page("Pay $30")
    codes = [code.replace("Counter", app) for app in apps for code in (LOOK, CLICK)]
    _, question = await until_asked(PageAgent(page, *codes[:-1:2], codes[-1]))
    assert question is not None and page.pressed == []


@pytest.mark.parametrize("switch", [
    f"import time\napp = {SECOND_APP}", f"print(1)\napp = {SECOND_APP}", f"app: object = {SECOND_APP}", 'app = computer.app(name="Second")',
    f"other = {SECOND_APP}\napp = {SECOND_APP}"])
async def test_a_switch_counts_whatever_comes_before_it_that_does_not_use_the_name(switch):
    page = Page("Pay $30")
    _, question = await until_asked(PageAgent(page, LOOK, switch + '\napp.read(view="image")', CLICK.replace("Counter", "Second")))
    assert question is not None and page.pressed == []


@pytest.mark.parametrize("code", [
    f'app.read(view="image")\napp = {SECOND_APP}', f"def look():\n    app.read()\nlook()\napp = {SECOND_APP}",
    f"if ready:\n    app = {SECOND_APP}\napp.read()", f"app = app or {SECOND_APP}",
    f"other = {SECOND_APP}\napp = other\napp.read()"])
def test_a_name_that_may_still_be_the_earlier_app_leaves_no_picture(code):
    given = GivenPictures()
    given.given(code, resolve(LOOK).names, PICTURE, 1)
    assert given.of("Second", 1) == []


async def test_a_step_with_a_risky_title_is_asked_about_once():
    agent = PageAgent(page := Page("Next"), LOOK, CLICK)
    agent.title = "Send the order"
    overlay, question = await until_asked(agent)
    await overlay.send("answer", task="t1", id=question.fields["id"], allow=True)
    await overlay.until("done")
    assert len(overlay.of("confirm")) == 1 and page.pressed == ["Next"]


async def test_a_click_that_a_guide_would_not_run_reads_nothing():
    page = Page("Pay $30")
    overlay = Overlay(PageAgent(page, LOOK, CLICK))
    await overlay.start(mode="guide")
    await overlay.until("done")
    assert page.reads == 0 and page.pressed == []


PICTURE_ONLY = picture(SIZE, 0, "")[1]
PICTURE = SimpleNamespace(data={"mcp_result": {"content": Page("9").run(LOOK)}})


@pytest.mark.parametrize("later, output, kept", [
    ("computer.app(name).read(view='image')", PICTURE, False),  # it may be of this app
    (LOOK, SimpleNamespace(data={"mcp_result": {"content": [{"type": "image", "data": "?"}]}}), False),
    (LOOK, SimpleNamespace(data={"mcp_result": {"content": [*Page("9").run(LOOK)[:1], *picture((9, 9), 0, "")[:1], PICTURE_ONLY]}}), False),
    (LOOK, SimpleNamespace(data={"content": "text"}), True),
    (LOOK.replace('"Counter"', "3"), SimpleNamespace(data={"mcp_result": {"content": superseded(SIZE, 0)}}), False),  # nor this
])
def test_the_last_picture_the_model_was_given_of_an_app(later, output, kept):
    given = GivenPictures()
    given.given(LOOK, {}, PICTURE, 1)
    assert given.of("Counter", 1) == [Seen(None, (0,), DELIVERED, COUNTER)]
    given.given(later, {}, output, 1)
    assert given.of("Counter", 1) == ([Seen(None, (0,), DELIVERED, COUNTER)] if kept else [])
    assert given.of("Counter", 2) == []  # a new driver session has no pictures


@pytest.mark.parametrize("name", ["app", "second"])
def test_an_app_that_a_function_of_an_earlier_call_read_again_keeps_no_older_picture(name):
    of_second = [{**block, "text": block["text"].replace("instance:0", "instance:1")} if "text" in block else block
                 for block in picture(SIZE, 0, "")]
    both = SimpleNamespace(data={"mcp_result": {"content": picture(SIZE, 0, "") + of_second}})
    given = GivenPictures()
    given.given(LOOK, {}, SimpleNamespace(data={"mcp_result": {"content": picture(SIZE, 2, " (window=2)")}}), 1)
    assert [seen.scope for seen in given.of("Counter", 1)] == [2]
    given.given(f'look()\n{name} = {SECOND_APP}\n{name}.read(view="image")', resolve(LOOK).names, both, 1)
    assert given.of("Counter", 1) == [] and given.of("Second", 1)[-1].app == "'instance:1'"


async def test_the_log_line_has_counts_and_the_time_and_no_text():
    page, lines, times = Page("Pay $30"), [], iter([1.0, 1.2504])
    check = PointLabels(lambda code: page.connection_call("computer_use", {"code": code}), lambda app: [Seen(None, (0,), DELIVERED, COUNTER)], None,
                        lambda event, **fields: lines.append((event, fields)), lambda: next(times), lambda: None)
    note, texts = await check.before(resolve(CLICK).aims)
    assert note is None and list(texts.values()) == ["Pay $30"]
    assert lines == [("click_point", {"points": 1, "read": 1, "moved": False, "ms": 250.4})]


@pytest.mark.parametrize("waited, again", [(0.2, False), (0.21, True)])
def test_only_a_slow_yes_is_followed_by_a_second_read(waited, again):
    assert _slow(SimpleNamespace(clock=lambda: waited), 0.0) is again


@pytest.mark.parametrize("code, aims", [
    (CLICK, [Aim("Counter", Place(830, 298, None))]),
    (CLICK + "\napp.click(at=(830, 298))\napp.click(at=(1, 2))", [Aim("Counter", Place(830, 298, None)), Aim("Counter", Place(1, 2, None))]),
    ('p = (1, 2)\ncomputer.app("X").double_click(at=p)', [Aim("X", Place(1, 2, None))]),
    ('computer.app("X").right_click((1.5, 2))', [Aim("X", Place(1.5, 2, None))]),
    ('computer.app("X").click(at=(1, 2), window=3)', [Aim("X", Place(1, 2, 3))]),
    ('a = computer.app("X")\na.click(at=a.point((1, 2), window=3))', [Aim("X", Place(1, 2, 3))]),
    ('a = computer.app("X")\na.click(at=a.point((1, 2), window=3), window=3)', [Aim("X", Place(1, 2, 3))]),
    ('a = computer.app("X")\na.click(at=a.point((1, 2), window=3), window=4)', []),
    ('computer.app("X").click(at=(1, 2), window=n)', []),
    ('for p in points:\n    computer.app("X").click(at=p)', []),
    ('app.click(at=(1, 2))', []), ('computer.app("X").click(at=(1, 2, 3))', []),
    ('computer.app("X").click()', []), ('computer.app("X").scroll((1, 2))', []),
    ('computer.app("X").click(ClickOption(count=2), at=(1, 2))', [Aim("X", Place(1, 2, None))]), ('computer.app("X").point((1, 2))', []),
])
def test_which_clicks_are_at_a_written_point(code, aims):
    assert resolve(code).aims == aims


def test_looking_for_the_app_of_a_click_counts_no_element_twice():
    assert resolve('pick(computer.app("X").element(n)).click()').unresolved == {"computed_number": 1}


CAPTURES = Path(__file__).parent / "fixtures" / "driver-two-windows"


class TwoWindows(Page):
    """Two windows of one size, with the driver's own captions. A point is taken in the newest picture of the app, or of
    the window it names (computer-use, input_image)."""

    captions = {None: "front.txt", 1: "other.txt"}

    def __init__(self, front, other, sizes=None):
        super().__init__(size=(900, 700))
        self.texts_of, self.newest = {None: front, 1: other}, None
        self.sizes = sizes or {}

    def run(self, code):
        page, read, out = self, [], io.StringIO()

        class App:
            def point(self, xy, window=None):
                return (*xy, window)

            def click(self, at=None):
                window = at[2] if len(at) == 3 else None
                page.pressed.append(page.texts_of[page.newest if window is None else None if window == 0 else window])

            def read(self, view="tree", visual="never", window=None, **_):
                page.newest = window
                page.reads += visual == "always"
                read.append(window)
                line = SimpleNamespace(label=page.texts_of[window], rect=(400, 288, 60, 20))
                return SimpleNamespace(source_screenshot=png(page.sizes.get(window, page.size)), text="",
                                       visual=SimpleNamespace(elements=[line], detail=""))

        with contextlib.redirect_stdout(out):
            exec(code, {"computer": SimpleNamespace(app=lambda *_: App())})
        if not read:
            return [{"type": "text", "text": out.getvalue()}]
        size = self.sizes.get(read[-1], self.size)
        width, height = size[0] + RULERS[0], size[1] + RULERS[1]
        text = (CAPTURES / self.captions[read[-1]]).read_text(encoding="utf-8").replace("964x738", f"{width}x{height}")
        return [{"type": "text", "text": text + "\n" + out.getvalue()},
                {"type": "image", "data": base64.b64encode(png((width, height))).decode(), "mimeType": "image/png"}]


OTHER = APP + 'app.read(view="both", window=1)'
AT = APP + "app.click(at=(430, 298))"
SCOPED = APP + "app.click(at=app.point((430, 298), window={}))"


@pytest.mark.parametrize("sizes", [{}, {1: (800, 600)}])
async def test_a_click_in_a_second_window_stays_in_that_window(sizes):
    page = TwoWindows("Front", "Other", sizes)
    agent = PageAgent(page, OTHER, AT, OTHER, AT)
    _, question = await until_asked(agent)
    assert question is None and agent.notes == [] and page.pressed == ["Other", "Other"] and page.reads == 2


@pytest.mark.parametrize("front, other, look, click", [
    ("Front", "Pay $30", OTHER, AT), ("Pay $30", "Other", LOOK, SCOPED.format(0)), ("Front", "Pay $30", OTHER, SCOPED.format(1))])
async def test_the_text_in_the_window_of_the_point_is_the_one_asked_about(front, other, look, click):
    _, question = await until_asked(PageAgent(page := TwoWindows(front, other), look, click))
    assert "Pay $30" in str(question.fields["question"]) and page.pressed == []


@pytest.mark.parametrize("window", [0, 1])
async def test_a_click_of_the_live_brain_is_asked_about(window):
    look = translate("look", {"app": 1, "window": window or None}, None)["code"]
    click = translate("click", {"app": 1, "title": "Add", "at": [478, 426]}, (900, 700), window=window)["code"]
    _, question = await until_asked(PageAgent(page := TwoWindows("加急 +¥30", "加急 +¥30"), look, click))
    assert question is not None and page.pressed == []


class Desk(Page):
    listed = "gnome-terminal-server"

    def run(self, code):
        if "list_apps()" in code:
            return [{"type": "text", "text": f"app=2 '{self.listed}' (running) \u00b7 1 window 'Page'"}]
        blocks = super().run(code.replace('view="both"', 'view="image"'))
        said = blocks[0]["text"].split("\n", 1)[1]
        head = f'Window 0, App: "{self.listed}"\nImage: Window 0\nTree: full\n0 window Page\n\t1 image Board\n'
        blocks[0]["text"] = "Action [dispatched]\n" * (".click(" in code) + head + said
        return blocks

    async def call(self, name, inputs):
        out = await super().call(name, inputs)
        out.data["content"] = "\n".join(block["text"] for block in out.data["mcp_result"]["content"] if block["type"] == "text")
        return out


class LiveAgent(PageAgent):
    def __init__(self, page, *replies):
        super().__init__(page)
        self.page = page
        self.brain = brain([[reply] for reply in replies])
        self.brain.opened = self._pictures.also

    def _rereads(self):
        return False  # as JiuwenAgent answers for a live brain, whose worker is reset at a pause

    async def run(self, query, conversation_id, on_event, authorize):
        self._on_event, self._authorize = on_event, authorize
        history = [SYSTEM, {"role": "user", "content": query}]
        while not self.page.pressed:
            call = (await self.brain.ask(history, TOOLS)).calls[0]
            checked = await screen(dict(call["args"]), authorize, element_check=self._element_check())
            if isinstance(checked, Call):
                data = (await self.toolkit.call("computer_use", checked.arguments)).data
                shown = [block["data"] for block in data["mcp_result"]["content"] if block["type"] == "image"]
                history += result(call["id"], data["content"], *shown[-1:])
            else:
                self.notes.append(checked)
                history += result(call["id"], checked)
        return "done"


OPENS = act(1, "open", app_name="Terminal", title="Open Terminal")
POINTS = act(2, "click", app=2, title="Add one more", at=[618, 356])


@pytest.mark.parametrize("first", [OPENS, {**OPENS, "args": {**OPENS["args"], "app_name": "gnome-terminal-server"}}, act(1, "look", app=2)])
async def test_the_first_live_click_at_a_point_after_an_open_is_asked_about_as_after_a_look(first):
    _, question = await until_asked(LiveAgent(page := Desk("Pay $30"), first, POINTS))
    assert "Pay $30" in str(question.fields["question"]) and page.pressed == []
    _, question = await until_asked(agent := LiveAgent(page := Desk("9"), first, POINTS))
    assert question is None and page.pressed == ["9"] and page.reads == 1 and agent.notes == []


@pytest.mark.parametrize("typed", ["  Terminal ", "Terminal" + "l" * 90])
async def test_a_name_that_open_shortens_still_leads_to_the_text_under_the_point(typed):
    _, question = await until_asked(LiveAgent(page := Desk("Pay $30"), {**OPENS, "args": {**OPENS["args"], "app_name": typed}}, POINTS))
    assert "Pay $30" in str(question.fields["question"]) and page.pressed == []


class Listed(Desk):
    rows = ("button Save", "button Save draft", "button Send", "button Replace", "[x] checkbox Verified", "[ ] checkbox Urgent")

    looks = 0

    async def call(self, name, inputs):
        out = await super().call(name, inputs)
        now = "Tree: deferred (18000 elements)." if self.looks else "Tree: full\n0 window Page" + "".join(f"\n\t{n} {row}" for n, row in enumerate(self.rows, 5))
        out.data["content"] = out.data["content"].replace("Tree: full\n0 window Page\n\t1 image Board", now)
        self.looks += 1
        return out


class ListedAgent(LiveAgent):
    def __init__(self, page, *replies):
        super().__init__(page, *replies)
        self.brain.by_number = self.ledger.labels.stand_for

    async def run(self, query, conversation_id, on_event, authorize):
        self.ledger.began(True)
        authorize.keep_names_of(self.ledger.labels, self.ledger.app_names)
        self._on_event, self._authorize = on_event, authorize
        history = [SYSTEM, {"role": "user", "content": query}]
        while (reply := await self.brain.ask(history, TOOLS)).calls:
            call = reply.calls[0]
            checked = await screen(dict(call["args"]), authorize, element_check=self._element_check())
            if isinstance(checked, Call):
                data = (await self.toolkit.call("computer_use", checked.arguments)).data
                on_event("tool_result", {"name": "computer_use", "result": {"content": [{"type": "text", "text": data["content"]}]}})
                shown = [block["data"] for block in data["mcp_result"]["content"] if block["type"] == "image"]
                history += result(call["id"], data["content"], *shown[-1:])
            else:
                self.notes.append(checked)
                history += result(call["id"], checked)
        self.brain.run_over()
        self.ledger.ended()
        return reply.text


EDITED, UNSAVED, SAVED = "Fill in the form", "Fill in the form, don't save it", "Fill in the form and save it"


async def clicked_at_points(request, *steps, tasks=1, safe=True):
    looks = [act(n, "look", app=2) for n in (1, 2)]
    steps = [step if isinstance(step, dict) else act(10 + n, "click", app=2, title=step, at=[618, 356]) for n, step in enumerate(steps)]
    between = [act(3, "finish", answer="ok")] if tasks == 2 else []
    agent = ListedAgent(page := Listed("Board"), looks[0], *between, looks[1], *steps, *(act(90 + n, "finish", answer="ok") for n in range(4)))
    overlay = Overlay(agent, confirm=safe)
    async with asyncio.timeout(10):
        for n in range(tasks):
            await overlay.send("start", task=f"t{n}", text=request, mode="act")
            while not (asked := overlay.of("confirm")) and len([e for e in overlay.events if e.type in ("done", "failed")]) <= n:
                await asyncio.sleep(0.001)
    if asked:
        await overlay.send("answer", task=asked[0].fields["task"], id=asked[0].fields["id"], allow=False)
    await asyncio.wait_for(overlay.session._worker, 5)
    await overlay.session.close()
    said = " ".join(agent.notes)
    return "asked" if asked else "refused" if "did not request" in said or "already has" in said else "ran", len(page.pressed)


def steps_at(*titles, places=((100, 100), (618, 356))):
    return act(20, "steps", app=2, actions=[{"do": "click", "title": title, "at": list(at)} for title, at in zip(titles, places)])


@pytest.mark.parametrize("tasks", [1, 2])
@pytest.mark.parametrize("request_, step, found", [
    (UNSAVED, "Choose Save", ("refused", 0)), (UNSAVED, "Click Save draft", ("refused", 0)), (EDITED, "Click Save draft", ("asked", 0)),
    (SAVED, "Click Save draft", ("ran", 1)), (SAVED, "Click Replace", ("asked", 0)),
    (UNSAVED, "Click Saved items", ("ran", 1)), (UNSAVED, "Click Save as type", ("ran", 1)),
    (UNSAVED, act(20, "click", app=2, title="Right-click Save", at=[618, 356], right=True), ("ran", 1)),
    (UNSAVED, steps_at("Click the name field", "Click Save draft"), ("refused", 0)), (EDITED, steps_at("Click Save", "Click the name field"), ("asked", 0)),
    (UNSAVED, steps_at("Click Save", "Click Verified", places=((618, 356), (618, 356))), ("refused", 0)),
    (UNSAVED, steps_at("Click Verified", "Click Save", places=((618, 356), (618, 356))), ("refused", 0))])
async def test_a_live_click_at_a_point_is_judged_as_the_listed_button_its_title_names(request_, step, found, tasks):
    assert await clicked_at_points(request_, step, tasks=tasks) == found


@pytest.mark.parametrize("title, found", [("勾选 Verified", ("refused", 0)), ("勾选 Urgent", ("ran", 1))])
async def test_a_live_click_at_the_point_of_a_box_that_is_ticked_already_is_refused(title, found):
    assert await clicked_at_points("勾选“Verified”，勾选“Urgent”", title) == found


@pytest.mark.parametrize("title, found", [("Click Save draft", ("refused", 0)), ("Click Save file", ("ran", 1))])
async def test_a_new_task_judges_a_point_by_the_part_of_a_long_list_that_the_last_one_was_given(monkeypatch, title, found):
    many = tuple(f"text Row number {n} with some more words in it to make it long" for n in range(1500))
    monkeypatch.setattr(Listed, "rows", ("button Save draft", *many, "button Save draft", "button Save file"))
    assert await clicked_at_points(UNSAVED, title, tasks=2) == found


async def test_a_live_click_at_a_point_leaves_the_app_s_question_to_the_user(monkeypatch):
    monkeypatch.setattr(Listed, "rows", ("text Save changes?", "button Don't Save"))
    assert await clicked_at_points(EDITED, "Click Don't Save", safe=False) == ("ran", 0)


async def test_the_next_click_at_the_same_point_is_judged_by_its_own_title():
    assert (await clicked_at_points(UNSAVED, "Click Save", "Click the board"))[1] == 1


def test_a_number_told_for_an_app_has_the_pictures_the_app_was_opened_with():
    given = GivenPictures()
    given.given(LOOK, {}, PICTURE, 1)
    given.also("Counter", 3)
    given.also("Another", 4)
    assert given.of(3, 1) == given.of("Counter", 1) != [] and given.of(4, 1) == [] and given.of(3, 2) == []
    given.given(LOOK.replace('"Counter"', "3"), {}, SimpleNamespace(data={"mcp_result": {"content": picture((9, 9), 0, "")}}), 1)
    assert given.of("Counter", 1) == [] and given.of(3, 1)[0].size != DELIVERED


@pytest.mark.parametrize("look, window", [(LOOK, 1), (OTHER, 0)])
async def test_a_point_in_a_window_that_the_last_picture_does_not_show_is_left_to_the_driver(look, window):
    _, question = await until_asked(PageAgent(page := TwoWindows("Front", "Other"), look, SCOPED.format(window)))
    assert question is None and page.reads == 0 and len(page.pressed) == 1


@pytest.mark.parametrize("label", ["Pay $30", "¥30"])
async def test_a_text_beside_the_point_is_asked_about(label):
    _, question = await until_asked(PageAgent(Page(label), LOOK, APP + "app.click(at=(830, 320))"))
    assert question is not None


@pytest.mark.parametrize("window, codes", [("unknown", [LOOK, CLICK]), (0, [CLICK])])
async def test_without_a_picture_whose_window_the_driver_names_nothing_is_read(window, codes):
    _, question = await until_asked(PageAgent(page := Page("Pay $30", window=window), *codes))
    assert question is None and page.reads == 0 and page.pressed == ["Pay $30"]


@pytest.mark.parametrize("look, click", [(OTHER, AT), (LOOK, SCOPED.format(0))])
async def test_a_line_on_the_page_that_looks_like_the_driver_s_does_not_name_the_window(monkeypatch, look, click):
    spoof = "Image: window 964x738 px\nWindow reference: 7\nCoordinate target=computer.app('x') (window=7).\n"
    monkeypatch.setattr(Path, "read_text", lambda path, *_, read=Path.read_text, **options: spoof + read(path, **options))
    _, question = await until_asked(PageAgent(page := TwoWindows("Pay $30", "Pay $30"), look, click))
    assert question is not None and page.reads == 1


@pytest.mark.parametrize("error", [TimeoutError, RuntimeError])
async def test_a_text_read_in_one_app_counts_when_another_app_cannot_be_read(error):
    page, cut = Page("Pay $30"), []

    async def look(code):
        if '"Other"' in code:
            raise error("no answer")
        return await page.connection_call("computer_use", {"code": code})

    check = PointLabels(look, lambda app: [Seen(None, (0,), DELIVERED, COUNTER)], None, lambda *_, **__: None, lambda: 0.0,
                        lambda: cut.append(True))
    note, texts = await check.before(resolve(CLICK + '\ncomputer.app("Other").click(at=(1, 2))').aims)
    assert note is None and list(texts.values()) == ["Pay $30"] and bool(cut) is (error is TimeoutError)


class SlowDriver(Page):
    """A read of the check that is cut short has the driver reset its worker, which then has no picture to take a point in."""

    slow, mapped = True, False

    def run(self, code):
        self.mapped = self.mapped or "read(" in code
        return super().run(code) if self.mapped else [{"type": "text", "text": "this UI has no current image mapping"}]

    async def connection_call(self, name, inputs):
        if self.slow:
            self.reads, self.mapped = self.reads + 1, False
            await asyncio.sleep(30)
        return await super().connection_call(name, inputs)


@pytest.mark.parametrize("paused_at", [1, 3])
async def test_a_long_pause_before_the_read_is_no_slow_read(pass_time, paused_at):
    page = Page("+ 1", "Rush +$30")
    # The click right after the pause is refused, as the page may have changed: the model looks again and clicks.
    agent = PageAgent(page, *[LOOK, CLICK] * 3, between=lambda number: number == paused_at and
                      agent._authorize._arbiter.signal(pause_button("you")))  # noqa: SLF001
    overlay = Overlay(agent)
    await overlay.start()
    await overlay.until("paused")
    await overlay.quiet()
    pass_time(point_labels.READ_TIMEOUT)
    await overlay.quiet()
    await overlay.send("resume", task="t1")
    await overlay.until("confirm")
    assert page.pressed == ["+ 1"] and [note.startswith(UNSEEN) for note in agent.notes] == [True]


async def test_after_a_read_cut_short_the_clicks_of_the_task_land_and_the_next_task_is_checked_again(monkeypatch):
    monkeypatch.setattr(point_labels, "READ_TIMEOUT", 0.05)
    page = SlowDriver("+ 1")
    overlay, question = await until_asked(PageAgent(page, *[LOOK, CLICK] * 3))
    assert question is None and page.pressed == ["+ 1"] * 2 and page.reads == 1
    page.slow, page.labels = False, ["Pay $30"]
    await overlay.send("follow_up", task="t1", text="Again")
    await overlay.until("confirm")
    assert len(page.pressed) == 2


BARE, IN_POPUP = "app.click(at=(830, 298))\n", "app.click(at=app.point((830, 298), window=2))\n"
IN_A_LOOP = "for x in (830, 840):\n    app.click(at=(x, 298))\n"  # points that the check does not know


class OnWindows(Page):
    """The driver on Windows: a picture after each click, and one for each window when the app has several."""

    several = False

    def run(self, code):
        blocks = super().run(code)
        if ".click(" in code:
            return blocks[:1] + superseded((90, 70), 0) + blocks[1:]
        shown = [0, 2] if self.several else []
        read = re.search(r"window=(\d)", code)
        shown = [int(read[1])] if read else shown
        return blocks[:1] + sum((picture(self.size, n, f" (window={n})") for n in shown), []) if shown else blocks


async def test_a_step_that_gives_a_picture_of_the_click_and_one_of_the_read_after_it_keeps_the_check():
    page = OnWindows("+ 1", "+ 1", "+ 1", "加急 +¥30")
    _, question = await until_asked(PageAgent(page, LOOK, *[CLICK + '\napp.read(view="image")'] * 4))
    assert "加急 +¥30" in str(question.fields["question"]) and page.pressed == ["+ 1"] * 3


@pytest.mark.parametrize("clicks", [IN_POPUP, BARE, IN_POPUP + BARE, IN_POPUP + IN_A_LOOP])
async def test_with_a_picture_for_each_of_two_windows_nothing_is_read(clicks):
    page = OnWindows("Next")
    page.several = True
    await until_asked(PageAgent(page, LOOK, APP + clicks))
    assert page.reads == 0


@pytest.mark.parametrize("target, kept", [("instance:0", False), ("instance:7", True)])
def test_a_picture_of_the_same_app_under_another_name_replaces_the_one_before(target, kept):
    given = GivenPictures()
    for code, name in ((LOOK, "instance:0"), ('computer.app(3).read(view="image")', target)):
        caption, image = picture(SIZE, 0, "")
        caption["text"] = caption["text"].replace("instance:0", name)
        given.given(code, {}, SimpleNamespace(data={"mcp_result": {"content": [*superseded(SIZE, 0), caption, image]}}), 1)
    assert bool(given.of("Counter", 1)) is kept and given.of(3, 1) != []


async def test_a_window_that_opened_after_the_look_stops_the_click():
    page = OnWindows("Pay $30")
    agent = PageAgent(page, LOOK, CLICK, between=lambda number: setattr(page, "several", number > 0))
    _, question = await until_asked(agent)
    assert question is None and page.pressed == [] and agent.notes == [point_labels.MOVED]


NO_POINTS = Seen(None, (), SIZE, "")
APP_WIDE, FIRST, SECOND = Seen(None, (0, 2), SIZE, COUNTER), Seen(0, (0,), SIZE, COUNTER), Seen(2, (2,), SIZE, COUNTER)


@pytest.mark.parametrize("pictures, window, chosen", [
    ([], None, None), ([FIRST, SECOND], None, None), ([FIRST, APP_WIDE], None, APP_WIDE), ([APP_WIDE, SECOND], None, SECOND),
    ([FIRST, SECOND, APP_WIDE], None, APP_WIDE), ([APP_WIDE, FIRST, SECOND], None, None), ([APP_WIDE, SECOND, FIRST], 2, SECOND),
    ([SECOND, APP_WIDE], 2, APP_WIDE), ([APP_WIDE], 1, None), ([NO_POINTS, APP_WIDE], None, APP_WIDE),
    ([APP_WIDE, NO_POINTS], None, None), ([APP_WIDE, NO_POINTS], 0, APP_WIDE),
])
def test_the_picture_that_a_point_is_taken_in(pictures, window, chosen):
    assert picture_of_point(pictures, window) == chosen


class Popup(Page):
    """An app with a second window. A point that names no window is taken in the newest picture of the app, whoever read it."""

    def __init__(self, fails):
        super().__init__(size=SIZE)
        self.newest, self.landed, self.looks, self.failing, self.slow = None, [], [], fails, False

    async def connection_call(self, name, inputs):
        await asyncio.sleep(30 if self.slow and "window=2" not in inputs["code"] else 0)
        return await super().connection_call(name, inputs)

    def run(self, code):
        page, shown, out = self, [], io.StringIO()

        class App:
            def point(self, xy, window=None):
                return (*xy, window)

            def click(self, at):
                window = at[2] if len(at) == 3 else None
                page.landed.append(page.newest if window is None else window)

            def read(self, view="tree", visual="never", window=None, **_):
                if visual == "always":
                    page.looks.append(window)
                    if len(page.looks) in page.failing:
                        raise RuntimeError("the window cannot be read")
                page.newest = window or 0
                shown.append((page.newest, "" if window is None else f" (window={window})"))
                line = SimpleNamespace(label="Next", rect=(800, 288, 60, 20))
                return SimpleNamespace(source_screenshot=png(SIZE), text="", visual=SimpleNamespace(elements=[line], detail=""))

        with contextlib.redirect_stdout(out):
            exec(code, {"computer": SimpleNamespace(app=lambda *_: App())})
        return [{"type": "text", "text": out.getvalue()}] + sum((picture(SIZE, *one) for one in shown), [])


BOTH = APP + 'app.read(view="image", window=2)\napp.read(view="image")'


@pytest.mark.parametrize("clicks, landed", [
    (BARE + IN_POPUP, [0, 2]), (IN_POPUP + BARE, [2, 0]), (IN_POPUP + IN_A_LOOP, [2, 0, 0]),
])
async def test_a_check_of_two_windows_leaves_the_app_s_newest_picture_as_the_model_has_it(clicks, landed):
    page = Popup(fails=[])
    await until_asked(PageAgent(page, BOTH, APP + clicks))
    assert page.landed == landed and page.looks == [2, None]


@pytest.mark.parametrize("slow", [True, False])
async def test_the_step_does_not_run_when_the_model_s_newest_picture_could_not_be_read_again(monkeypatch, slow):
    monkeypatch.setattr(point_labels, "READ_TIMEOUT", 0.05)
    page = Popup(fails=[2])
    page.slow = slow
    agent = PageAgent(page, BOTH, APP + BARE + IN_POPUP)
    await until_asked(agent)
    assert page.landed == [] and agent.notes == [point_labels.MOVED]
