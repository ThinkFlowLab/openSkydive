"""A desktop for tests of undo: it runs the driver's code on windows with text fields, and shows them as the driver does."""
import contextlib
import io
import traceback
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace


@dataclass
class Box:
    name: str
    text: str = ""
    role: str = "text field"
    secret: bool = False
    broken: bool = False  # the driver cannot read its text
    completes: str = ""  # what the app adds to a text by itself


@dataclass
class Window:
    title: str
    boxes: list[Box]


@dataclass
class UndoDesktop:
    apps: dict[str, list[Window]]
    aliases: dict[str, tuple[str, ...]] = field(default_factory=dict)
    typed: list[tuple[str, str]] = field(default_factory=list)  # (field, text) of each typing
    calls: list[tuple[str, str]] = field(default_factory=list)
    opened: list[str] = field(default_factory=list)  # apps that a read started
    before_call: object = None  # called with the title and the code before each call runs
    after_call: object = None  # and once it ran
    keeps_text: bool = False  # typing is accepted and changes nothing
    first: int = 1  # the number of the first element: another one after each reset
    root: str = "standard window {}"  # how the first element of a window is shown
    resets_fail: bool = False

    @asynccontextmanager
    async def turn(self):
        yield

    async def call(self, title, code):
        self.calls.append((str(title), code))
        if self.before_call is not None:
            await self.before_call(title, code)
        out = io.StringIO()
        computer = SimpleNamespace(list_apps=self._list, app=lambda name: _App(self, name))
        with contextlib.redirect_stdout(out):
            try:
                exec(code, {"computer": computer})  # noqa: S102 - the bridge's own code, on this stand-in
            except Exception:  # noqa: BLE001 - as the driver: an error in the code is the call's answer
                return {"content": [{"type": "text", "text": out.getvalue() + traceback.format_exc()}], "isError": True}
        if self.after_call is not None:
            await self.after_call(title, code)
        return {"content": [{"type": "text", "text": out.getvalue()}], "isError": False}

    async def reset(self):
        if self.resets_fail:
            raise ConnectionError("no answer")
        self.first += 1000

    async def close(self):
        pass

    def _list(self):
        return [SimpleNamespace(display_name=name, is_running=True, visible_window_count=len(windows), aliases=self.aliases.get(name, ()))
                for name, windows in self.apps.items()]

    def numbered(self, app):
        """Each window with the number of its root, and its boxes with theirs."""
        number, shown = self.first, []
        for name, windows in self.apps.items():
            for window in windows:
                root, number = number, number + 1
                boxes = {}
                for box in window.boxes:
                    boxes[number], number = box, number + 1
                if name == app:
                    shown.append((window, root, boxes))
        return shown


class _App:
    def __init__(self, desktop, name):
        self._desktop = desktop
        self._name = next((known for known in desktop.apps if name == known or name in desktop.aliases.get(known, ())), None)
        if self._name is None:
            desktop.opened.append(name)
            raise LookupError(f"no app {name!r}")

    def read(self, *, view, full, window=None):
        shown = self._desktop.numbered(self._name)
        if window is None and len(shown) > 1:
            print(f'App: "{self._name}".')
            for ref, (each, _, _) in enumerate(shown):
                print(f'Window {ref}: "{each.title}" (not expanded); window={ref}')
            print("Tree: not expanded; no unique observation window was selected.")
            return
        each, root, boxes = shown[window or 0]
        print(f"Window {window or 0}, App: \"{self._name}\"; computer.app('instance:7').read(window={window or 0}).\nTree: full")
        title = f'"{each.title}"' if "," in each.title else each.title
        print(f'{root} {self._desktop.root.format(title)}, Actions: "AXRaise"')
        for number, box in boxes.items():
            value = "Protected: true, Value: •••" if box.secret else f'Value: {box.text or chr(34) * 2}'
            print(f"\t{number} {box.role} (text-input) {box.name}, {value}")
        print("Native notes (original element references):")
        for number, box in boxes.items():
            print(f'\t{number} {box.role}: Selected text: ""')

    def element(self, number):
        box = next((boxes[number] for _, _, boxes in self._desktop.numbered(self._name) if number in boxes), None)
        if box is None:
            raise LookupError(f"no element {number}")
        return _Element(self._desktop, box)


@dataclass
class _Element:
    desktop: UndoDesktop
    box: Box

    def read_text(self, *, length):
        assert not self.box.secret, "a password field was read"
        if self.box.broken:
            raise RuntimeError("this element has no complete captured text source")
        page = SimpleNamespace(text=self.box.text[:length], next="more" if len(self.box.text) > length else None)
        print(page.text)  # as the driver, which shows what it read
        return page

    def type_text(self, text, *, replace=False):
        self.desktop.typed.append((self.box.name, text))
        if not self.desktop.keeps_text:
            self.box.text = (text if replace else self.box.text + text) + self.box.completes
