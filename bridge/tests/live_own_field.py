"""Can a typed letter join the Ctrl that the driver borrows to replace the text of a field in front? Windows only. No model, no key.

  bridge\\.venv\\Scripts\\python.exe bridge\\tests\\live_own_field.py

A small program draws a field of its own, which takes no text range and no selection message. To replace its text the driver has to send
Ctrl+A. The field notes each key and whether Ctrl was down with it. With the window in front and letters typed meanwhile, no letter may
come with Ctrl. At the back the replacement must still work. It takes the front and the keyboard.
"""

import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from importlib import import_module
from pathlib import Path

BRIDGE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(BRIDGE), str(BRIDGE.parent / "qa" / "live")]
from openskydive_bridge.foreground import WindowsShow  # noqa: E402
from tests.live_notepad_keys import types_a_letter, until  # noqa: E402

TITLE, NEW, ROUNDS = "openSkydive own field", "new", 40
PROGRAM = r"""param($log)
Add-Type -ReferencedAssemblies System.Windows.Forms,System.Drawing -TypeDefinition @'
using System; using System.IO; using System.Drawing; using System.Windows.Forms;
public class Own : Control {
  public string Log; bool all; string text = "start";
  public Own() {
    SetStyle(ControlStyles.Selectable | ControlStyles.UserPaint, true); TabStop = true; Width = 300; Height = 30; BackColor = Color.White;
    AccessibleRole = AccessibleRole.Text; AccessibleName = "Field";
  }
  void Note(string what) { File.AppendAllText(Log, what + "|" + text + "\n"); Invalidate(); }
  protected override bool IsInputKey(Keys key) { return true; }
  protected override void OnKeyDown(KeyEventArgs e) {
    if (e.Control && e.KeyCode == Keys.A) all = true;
    if (e.Control && e.KeyCode == Keys.X && all) { text = ""; all = false; }
    if (e.Control && e.KeyCode == Keys.V) { text = (all ? "" : text) + Clipboard.GetText(); all = false; }
    Note((e.Control ? "Ctrl+" : "") + e.KeyCode); base.OnKeyDown(e);
  }
  protected override void OnKeyPress(KeyPressEventArgs e) { if (e.KeyChar >= ' ') { text = (all ? "" : text) + e.KeyChar; all = false; Note("char"); } }
  protected override void OnPaint(PaintEventArgs e) { e.Graphics.DrawString(text, Font, Brushes.Black, 2, 2); }
  protected override AccessibleObject CreateAccessibilityInstance() { return new Shown(this); }
  class Shown : ControlAccessibleObject {
    readonly Own own; public Shown(Own field) : base(field) { own = field; }
    public override AccessibleRole Role { get { return AccessibleRole.Text; } }
    public override string Value { get { return own.text; } set { } }
    public override AccessibleStates State { get { return AccessibleStates.Focusable | (own.Focused ? AccessibleStates.Focused : AccessibleStates.None); } }
  }
}
'@
$form = New-Object Windows.Forms.Form -Property @{ Text = 'openSkydive own field'; Width = 400; Height = 200 }
$own = New-Object Own -Property @{ Log = $log; Left = 20; Top = 20 }
$form.Controls.Add($own); $form.Add_Shown({ $own.Focus() | Out-Null }); [Windows.Forms.Application]::Run($form)
"""


@dataclass(frozen=True)
class Round:
    keys: list[str]  # that the field got, each with Ctrl+ where Ctrl was down
    text: str
    answer: str


def in_front(each: Round) -> str:
    """What is wrong when letters were typed into the window in front, or nothing."""
    if "Ctrl+X" in each.keys:
        return f"a letter joined the borrowed Ctrl: {each.keys[:12]}, the text is {each.text!r}"
    return "" if "nothing was typed" in each.answer else f"not refused: {each.keys[:12]}; {each.answer[:200]!r}"


def at_the_back(each: Round) -> str:
    if "Ctrl+A" not in each.keys:
        return f"the driver took another way, so this shows nothing: {each.keys[:12]}; {each.answer[:200]!r}"
    return "" if each.text == NEW else f"the text is {each.text!r}; {each.answer[:200]!r}"


class Field:
    def __init__(self) -> None:
        folder = Path(tempfile.mkdtemp(prefix="openskydive-own-"))
        script, self._log = folder / "own.ps1", folder / "log.txt"
        script.write_text(PROGRAM, encoding="utf-8")
        self._log.write_text("", encoding="utf-8")
        self._program = subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", str(script), str(self._log)],
                                         creationflags=subprocess.CREATE_NO_WINDOW)
        self.window = until(lambda: next((window for window, title, _ in WindowsShow()._listed() if title == TITLE), None), "the field did not open")
        self.computer = import_module("computer_use").Computer()
        row = until(lambda: next((row for row in self.computer.list_windows(app_name="powershell").windows if row.title == TITLE), None),
                    "the driver does not list the field")
        self.app, self.ref = self.computer.app(row.app_id), row.window_ref

    def bring(self) -> None:
        until(lambda: WindowsShow().bring(self.window) or None, "the field did not come to the front")
        time.sleep(0.5)

    def does(self, act: Callable[[], object]) -> Round:
        seen = len(self._log.read_text(encoding="utf-8-sig").splitlines())
        try:
            answer = str(act())
        except Exception as error:  # noqa: BLE001 - the words are judged and printed
            answer = f"error: {error}"
        time.sleep(0.3)
        lines = [line.partition("|") for line in self._log.read_text(encoding="utf-8-sig").splitlines()[seen:]]
        return Round([key for key, _, _ in lines], lines[-1][2] if lines else "", answer)

    def replace(self) -> object:
        return self.app.element("Field", window=self.ref, fresh=True).type_text(NEW, replace=True)

    def close(self) -> None:
        self._program.kill()
        self.computer.close()


def while_typing(act: Callable[[], Round]) -> Round:
    over = threading.Event()

    def types() -> None:
        while not over.is_set():
            types_a_letter(0.004)

    typing = threading.Thread(target=types)
    typing.start()
    try:
        return act()
    finally:
        over.set()
        typing.join()


def main() -> int:
    field, failed = Field(), 0
    notepad = subprocess.Popen(["notepad.exe"])
    try:
        time.sleep(2)
        back = [at_the_back(field.does(field.replace)) for _ in range(3)]
        field.bring()
        front = [in_front(while_typing(lambda: field.does(field.replace))) for _ in range(ROUNDS)]
        for what, wrong in (("at the back", back), ("in front, with letters typed meanwhile", front)):
            bad = [each for each in wrong if each]
            failed += bool(bad)
            print(f"{'FAIL' if bad else 'PASS'} replacing the text of a field of its own, {what}: {len(wrong) - len(bad)} of {len(wrong)}", *bad[:4], sep="\n    ", flush=True)
    finally:
        notepad.kill()
        field.close()
    return min(failed, 1)


if __name__ == "__main__":
    raise SystemExit(main())
