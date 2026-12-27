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
    resets: int = 0
    numbers: list = field(default_factory=list)  # each element read since the last reset: as the driver's, they begin at 0 again
    names: dict = field(default_factory=dict)  # what the calls since then left
    secrets_read: int = 0
    root: str = "standard window {}"  # how the first element of a window is shown
    resets_fail: bool = False

    @asynccontextmanager
    async def turn(self):
        yield

    async def call(self, title, code, *, front_keys=False):
        self.calls.append((str(title), code))
        if self.before_call is not None:
            await self.before_call(title, code)
        out = io.StringIO()
        computer = SimpleNamespace(list_apps=self._list, app=lambda name: _App(self, name))
        with contextlib.redirect_stdout(out):
            try:
                exec(code, self.names | {"computer": computer}, self.names)  # noqa: S102 - the bridge's own code, on this stand-in
            except Exception:  # noqa: BLE001 - as the driver: an error in the code is the call's answer
                return {"content": [{"type": "text", "text": out.getvalue() + traceback.format_exc()}], "isError": True}
        if self.after_call is not None:
            await self.after_call(title, code)
        return {"content": [{"type": "text", "text": out.getvalue()}], "isError": False}

    async def reset(self):
        if self.resets_fail:
            raise ConnectionError("no answer")
        self.resets += 1
        self.begins_anew()

    def begins_anew(self):
        """Also without the bridge asking for it: when the driver's worker has died, the next call is run in another."""
        self.numbers, self.names = [], {}

    async def close(self):
        pass

    def _list(self):
        return [SimpleNamespace(display_name=name, is_running=True, visible_window_count=len(windows), aliases=self.aliases.get(name, ()))
                for name, windows in self.apps.items()]

    def number(self, element):
        """The element's number: the next one when it is read for the first time."""
        known = next((at for at, each in enumerate(self.numbers) if each is element), None)
        if known is None:
            self.numbers.append(element)
        return len(self.numbers) - 1 if known is None else known


class _App:
    def __init__(self, desktop, name):
        self._desktop = desktop
        self._name = next((known for known in desktop.apps if name == known or name in desktop.aliases.get(known, ())), None)
        if self._name is None:
            desktop.opened.append(name)
            raise LookupError(f"no app {name!r}")

    def read(self, *, view, full, window=None):
        shown = self._desktop.apps[self._name]
        if window is None and len(shown) > 1:
            print(f'App: "{self._name}".')
            for ref, each in enumerate(shown):
                print(f'Window {ref}: "{each.title}" (not expanded); window={ref}')
            print("Tree: not expanded; no unique observation window was selected.")
            return
        each = shown[window or 0]
        root, boxes = self._desktop.number(each), {self._desktop.number(box): box for box in each.boxes}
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
        if number >= len(self._desktop.numbers):
            raise LookupError(f"no element {number}")
        return _Element(self._desktop, self._desktop.numbers[number])


@dataclass
class _Element:
    desktop: UndoDesktop
    box: Box

    def read_text(self, *, length):
        self.desktop.secrets_read += self.box.secret
        if self.box.broken:
            raise RuntimeError("this element has no complete captured text source")
        page = SimpleNamespace(text=self.box.text[:length], next="more" if len(self.box.text) > length else None)
        print(page.text)  # as the driver, which shows what it read
        return page

    def type_text(self, text, *, replace=False):
        self.desktop.typed.append((self.box.name, text))
        if not self.desktop.keeps_text:
            self.box.text = (text if replace else self.box.text + text) + self.box.completes
