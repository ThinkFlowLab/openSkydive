"""Does Background mode leave the window you are using alone? The same cases on macOS, Windows and Linux (X11).

  bridge/.venv/bin/python qa/live/background.py --out DIR                       # no model, no key: scripted steps
  bridge/.venv/bin/python qa/live/background.py --out DIR --brain live --runs 3 # the real model

It opens real windows and sends real input: hands off the mouse and keyboard while it runs. See README.md.
"""
import argparse
import faulthandler
import io
import json
import os
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager, redirect_stdout
from dataclasses import asdict, dataclass, field
from pathlib import Path

from computer_use import Computer
from PIL import Image

from background_rules import ACT_SHOWS, ALONE, FIRST_LETTER, Evidence, Verdict, judge, scripted_code
from bridge_task import ENDINGS, Bridge
from form_page import DryPage
from openskydive_bridge.confirmation import TAKE_OVER_ALLOW
from openskydive_bridge.foreground import desktop_foreground, front_reader
from openskydive_bridge.plan_steps import tree_words
from openskydive_bridge.undo_log import may_be_secret

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent / "demo"), str(HERE.parents[1] / "bridge")]
import demo_platform  # noqa: E402
from tests.jiuwen_stand_ins import ScriptedModel, text_reply, tool_reply  # noqa: E402

CASES = ("driver", "task", "typing", "covered", "act")
SPOKEN = "voice"  # asked for by name: it needs GEMINI_API_KEY, the local speech models and macOS
TITLE = "Planner test page"
TASK = f'In the "{TITLE}" window, type the name Ada, pick Banana, light the star, then submit the form.'
TARGET_AT = (80, 60, 700, 700)  # x, y, width, height
FRONT_AT = {"covered": "820x820+20+30"}  # over the whole target; the other cases leave part of it in sight
FRONT_BESIDE = "420x300+500+420"
LETTERS = "abcdefghijklmnopqrstuvwxyz"
# The page says where its canvas is, in window points; the driver's image of the window is then only a matter of scale.
GEOMETRY = b"""<script>setTimeout(() => { const r = document.getElementById("star").getBoundingClientRect();
post({op: "geometry", value: {width: outerWidth, x: r.left + 45, y: outerHeight - innerHeight + r.top + 45}}); }, 1000)</script>"""


class TargetPage(DryPage):
    def __init__(self) -> None:
        super().__init__()
        self.geometry: dict[str, float] = {}

    def document(self) -> bytes:
        return super().document() + GEOMETRY

    def apply(self, op: dict) -> None:
        if op.get("op") == "geometry":
            self.geometry = op["value"]
        else:
            super().apply(op)


def wait_for(what: Callable[[], object], seconds: float) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if what():
            return True
        time.sleep(0.1)
    return False


@dataclass
class Front:
    """The front window's process and what it has reported."""

    process: subprocess.Popen
    pid: int = 0
    text: str = ""
    focused: bool = False
    focus_losses: int = 0
    pointer_moves: int = 0

    def listen(self) -> None:
        for line in self.process.stdout:
            match json.loads(line):
                case {"pid": pid}:
                    self.pid = pid
                case {"text": text}:
                    self.text = text
                case {"focus": focused}:
                    self.focus_losses += self.focused and not focused
                    self.focused = focused
                case {"pointer": _}:
                    self.pointer_moves += 1


@dataclass(frozen=True)
class Desk:
    page: TargetPage
    front: Front
    target_pid: int
    app: str
    star: tuple[int, int]
    ready: bool


def browser_command(browser: str, profile: Path, url: str) -> list[str]:
    x, y, width, height = TARGET_AT
    flags = [] if sys.platform == "darwin" else demo_platform.browser_flags()
    return [browser, f"--user-data-dir={profile}", f"--app={url}", f"--window-position={x},{y}",
            f"--window-size={width},{height}", "--no-first-run", "--no-default-browser-check",
            "--disable-features=Translate,TranslateUI", "--lang=en-US", *flags]


def find_target(page: TargetPage) -> tuple[str, tuple[int, int]] | None:
    """The driver's name of the page's app, and the star's place in its window's image."""
    with redirect_stdout(io.StringIO()), Computer() as computer:  # the driver prints what it reads
        def titled() -> list:
            return [app for app in computer.list_apps() if TITLE in app.window_titles]
        if not wait_for(titled, 15) or not wait_for(lambda: page.geometry, 5):
            if page.geometry:
                raise RuntimeError(f"the driver lists no app with a window titled {TITLE!r}")
            return None
        [app] = titled()
        window = computer.app(app.id)
        window.read()  # window 0 is only known once the app was read
        shot = window.read(view="image", window=0).screenshot
    scale = Image.open(io.BytesIO(bytes(shot))).width / page.geometry["width"]
    return app.display_name, (round(page.geometry["x"] * scale), round(page.geometry["y"] * scale))


@contextmanager
def desk(case: str, browser: str, front_app: Callable[[], int | None]) -> Iterator[Desk]:
    """The target's window, then the front window over it, each seen in front once: that also proves the reader."""
    env = None if sys.platform == "darwin" else demo_platform.browser_env()
    scratch = Path(tempfile.mkdtemp(prefix="qa-background-"))
    page = TargetPage().start()
    opened: list[subprocess.Popen] = []
    try:
        for attempt in "12":
            page.geometry = {}
            target = subprocess.Popen(browser_command(browser, scratch / attempt, page.url), env=env,
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            opened.append(target)
            target_seen = wait_for(lambda: front_app() == target.pid, 60)  # a browser's first start on a machine is slow
            if found := find_target(page):
                break
            print("::warning::The browser did not load the page", flush=True)
            target.terminate()
            target.wait(timeout=10)
        else:
            raise RuntimeError("the browser did not load the page twice")
        app, star = found
        window = subprocess.Popen([sys.executable, str(HERE / "background_front.py"), FRONT_AT.get(case, FRONT_BESIDE)],
                                  stdout=subprocess.PIPE, text=True)
        opened.append(window)
        front = Front(window)
        threading.Thread(target=front.listen, daemon=True).start()
        front_seen = wait_for(lambda: front.focused and front_app() == front.pid, 15)
        # Windows lets any app come forward until somebody has typed or clicked, which nobody has on a test machine.
        if front_seen:
            with Computer() as computer:
                press(computer, FIRST_LETTER)
            front_seen = wait_for(lambda: front.text == FIRST_LETTER, 5)
        time.sleep(1.0)
        front.focus_losses = front.pointer_moves = 0
        yield Desk(page, front, target.pid, app, star, target_seen and front_seen)
    finally:
        for process in reversed(opened):
            process.terminate()
            process.wait(timeout=10)
        page.close()
        shutil.rmtree(scratch, ignore_errors=True)


def press(computer: Computer, letter: str) -> None:
    """Types as a person does: to whatever has the keyboard focus."""
    if sys.platform.startswith("linux"):
        subprocess.run(["xdotool", "type", letter], check=True, timeout=5)
    else:
        computer.type_text(letter)


@dataclass
class Watch:
    """Samples the app in front, and in the typing case types into the front window as the person would."""

    front_app: Callable[[], int | None]
    front_pid: int
    types: bool
    fronts: list[int | None] = field(default_factory=list)
    typed: str = FIRST_LETTER
    over: threading.Event = field(default_factory=threading.Event)

    def sample(self) -> None:
        while not self.over.wait(0.1):
            self.fronts.append(self.front_app())

    def type(self) -> None:
        with Computer() as computer:
            while not self.over.wait(0.25) and self.front_app() == self.front_pid:  # never into another window
                letter = LETTERS[len(self.typed) % len(LETTERS)]
                press(computer, letter)
                self.typed += letter

    @contextmanager
    def running(self) -> Iterator[None]:
        threads = [threading.Thread(target=run) for run in (self.sample, *([self.type] if self.types else []))]
        for thread in threads:
            thread.start()
        try:
            yield
        finally:
            self.over.set()
            for thread in threads:
                thread.join()
            time.sleep(0.5)  # the last letter's own report


@dataclass(frozen=True)
class Outcome:
    ending: str
    takeovers: int = 0
    paused: str | None = None


def by_driver(place: Desk) -> Outcome:
    """The steps straight through the driver: no bridge, no model."""
    with redirect_stdout(io.StringIO()), Computer() as computer:
        for title, code in scripted_code(place.app, place.star, sys.platform):
            try:
                exec(code, {"computer": computer})  # noqa: S102 - the suite's own four steps
            except Exception as error:  # noqa: BLE001 - whatever the driver refuses is this case's result
                return Outcome(f"{title}: {type(error).__name__}: {error}"[:300])
    return Outcome("done")


def events_of(bridge: Bridge, timeout: float, log_file: Path) -> Iterator[dict]:
    """The bridge's events until the time is up, each written to the log without its picture of the window."""
    deadline = time.monotonic() + timeout
    with log_file.open("w", encoding="utf-8") as log:
        while (left := deadline - time.monotonic()) > 0:
            try:
                event = json.loads(bridge.q.get(timeout=left)[1])
            except queue.Empty:
                return
            log.write(json.dumps({key: value for key, value in event.items() if key != "preview"}, ensure_ascii=False) + "\n")
            yield event


def by_bridge(bridge: Bridge, command: dict, timeout: float, log_file: Path) -> Outcome:
    """One task through the real bridge. A question to take over the mouse and keyboard is answered Skip."""
    takeovers, task = 0, command["task"]
    bridge.send(command)
    for event in events_of(bridge, timeout, log_file):
        match event:
            case {"type": "confirm", "id": question, "allow": allow}:
                takeovers += allow == TAKE_OVER_ALLOW
                bridge.send({"type": "answer", "task": task, "id": question, "allow": allow != TAKE_OVER_ALLOW})
            case {"type": "paused"}:
                return Outcome("a pause", takeovers, event.get("reason") or "no reason given")
            case {"type": "done"}:
                return Outcome("done", takeovers)
            case {"type": ending} if ending in ENDINGS:
                return Outcome(f"{ending}: {event.get('reason')}", takeovers)
    return Outcome("timeout", takeovers)  # the caller closes the bridge, which ends a task still running


def step_replies(requests: list[dict]) -> list[str]:
    """What the driver answered to each scripted step, as the model was told it."""
    def text(content: str | list[dict]) -> str:
        return content if isinstance(content, str) else "\n".join(part.get("text", "") for part in content)

    return [text(message["content"]) for message in (requests[-1]["messages"] if requests else [])
            if message["role"] == "tool"]


def type_name(app: str, request: dict) -> dict:
    """The form includes a password. Use the Name field number from this bridge session's latest read."""
    results = step_replies([request])
    fields = tree_words(results[-1]) if results else {}
    names = [n for n, label in fields.items()
             if re.match(r"^text field(?: [(][^)]*[)])? Name(?:,|$)", label) and not may_be_secret([label])]
    if len(names) != 1:
        return text_reply("Cannot identify the Name field.")
    code = f'computer.app({json.dumps(app)}).element({names[0]}).type_text("Ada")'
    return tool_reply(("computer_use", {"title": "Type the name", "code": code}))


def through_bridge(place: Desk, case: str, brain: str, timeout: float, out: Path, label: str) -> Outcome:
    model = None
    if brain == "scripted":
        steps = [("List the running apps", "print(computer.list_apps())"),  # Act brings a window forward by its listed title
                 *scripted_code(place.app, place.star, sys.platform)]
        replies = [tool_reply(("computer_use", {"title": t, "code": c})) for t, c in steps]
        if sys.platform == "darwin":
            read = f"computer.app({json.dumps(place.app)}).read(full=True)"
            replies[1:2] = [tool_reply(("computer_use", {"title": "Read the form", "code": read})),
                            lambda request: type_name(place.app, request)]
        model = ScriptedModel([*replies, text_reply("Done.")])
        os.environ.update(model.env)
    bridge = Bridge(out, label, private_app=place.app if brain == "live" else None)  # it refuses the list
    command = {"type": "start", "task": label, "text": TASK, "mode": "act", **({} if case == "act" else {"background": True})}
    try:
        return by_bridge(bridge, command, timeout, out / f"{label}.events.jsonl")
    finally:
        bridge.close()
        if model is not None:
            model.close()
            (out / f"{label}.steps.json").write_text(json.dumps(step_replies(model.requests), indent=1, ensure_ascii=False),
                                                     encoding="utf-8")


def spoken(place: Desk, args: argparse.Namespace, label: str) -> Outcome:
    from background_voice import by_voice  # its parts exist on macOS only

    # The front window's app is shared too: a spoken task looks at the app in front first, as it does for a person.
    front_name = desktop_foreground().name(place.front.pid)
    return Outcome(*by_voice((place.app, front_name), label, args.timeout, args.out))


def front_app_reader() -> Callable[[], int | None]:
    """The window manager may still be starting."""
    for _ in range(50):
        if (reader := front_reader()) is not None:
            return reader
        time.sleep(0.2)
    raise SystemExit("the app in front cannot be read here (on Linux: X11 with a window manager is needed)")


def run_case(case: str, args: argparse.Namespace, label: str) -> Evidence:
    front_app = front_app_reader()
    with desk(case, args.browser, front_app) as place:
        watch = Watch(front_app, place.front.pid, case == "typing")
        with watch.running():
            match case:
                case "driver":
                    outcome = by_driver(place)
                case _ if case == SPOKEN:
                    outcome = spoken(place, args, label)
                case _:
                    outcome = through_bridge(place, case, args.brain, args.timeout, args.out, label)
            time.sleep(0.5)  # an app that comes forward just after the last step counts
        return Evidence(case=case, system=sys.platform, front_pid=watch.front_pid, target_pid=place.target_pid,
                        ready=place.ready, form=dict(place.page.state), fronts=tuple(watch.fronts),
                        focus_losses=place.front.focus_losses, pointer_moves=place.front.pointer_moves,
                        typed=watch.typed, received=place.front.text, **asdict(outcome))


def options() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cases", nargs="+", choices=(*CASES, SPOKEN), default=CASES)
    parser.add_argument("--brain", choices=("scripted", "live"), default="scripted")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--browser", default=os.environ.get("DEMO_BROWSER") or
                        ("" if sys.platform == "darwin" else demo_platform.browser()[0]),
                        help="macOS: Google Chrome for Testing's program, so that your own Chrome is never the target")
    args = parser.parse_args()
    if not args.browser:
        parser.error("--browser is needed here")
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    return args


def judged(case: str, args: argparse.Namespace, run: int) -> Verdict:
    label = f"{case}-{'live' if case == SPOKEN else args.brain}-{run}"
    evidence = run_case(case, args, label)
    verdict, why = judge(evidence)
    with (args.out / "runs.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps({"label": label, "verdict": verdict.value, "why": why, **asdict(evidence)}) + "\n")
    print(f"{verdict.value} {label}{': ' if why else ''}{'; '.join(why)}", flush=True)
    return verdict


def main() -> int:
    faulthandler.enable()
    args = options()
    skipped = {**({} if sys.platform in ACT_SHOWS else {"act": "Act mode brings no app forward on this system"}),
               **({} if sys.platform in ALONE else {"driver": "the driver alone asks nobody before it takes the mouse here"})}
    cases = [case for case in args.cases if case not in skipped]
    for case in sorted(skipped.keys() & set(args.cases)):
        print(f"SKIP {case}: {skipped[case]}", flush=True)
    verdicts = [judged(case, args, run) for case in cases for run in range(1 if case == "driver" else args.runs)]
    return 0 if verdicts and all(verdict is Verdict.PASS for verdict in verdicts) else 1


if __name__ == "__main__":
    raise SystemExit(main())
