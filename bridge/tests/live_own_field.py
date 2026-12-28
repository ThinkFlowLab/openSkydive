"""Can a typed letter join the Ctrl that the driver borrows to replace the text of a field in front? Windows only. No model, no key.

  bridge\\.venv\\Scripts\\python.exe bridge\\tests\\live_own_field.py

A small program draws a field of its own, which takes no text range, no selection message and no value that is set. To replace its text
the driver has to send Ctrl+A. The field notes each key with its moment, and whether Ctrl was down with it. With the window in front, a
letter is typed around that moment, another moment in each round. No key may come with Ctrl there, and the old text must stay whole. At the
back the replacement must still work. It takes the front and the keyboard.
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

TITLE, NEW, ROUNDS = "openSkydive own field", "new", 60
PROGRAM = r"""param($log)
$ErrorActionPreference = 'Stop'
Add-Type -ReferencedAssemblies System.Windows.Forms,System.Drawing,Accessibility -TypeDefinition @'
using System; using System.Diagnostics; using System.IO; using System.Drawing; using System.Windows.Forms;
public class Own : Control {
  public string Log; bool all; string text = "start";
  public Own() {
    SetStyle(ControlStyles.Selectable | ControlStyles.UserPaint, true); TabStop = true; Width = 300; Height = 30; BackColor = Color.White;
    AccessibleRole = AccessibleRole.Text; AccessibleName = "Field";
  }
  void Note(string what) { File.AppendAllText(Log, Stopwatch.GetTimestamp() / (double)Stopwatch.Frequency + "|" + what + "|" + text + "\n"); Invalidate(); }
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
    before: str  # the text of the field
    text: str  # and then
    answer: str
    ctrl_after_s: float | None  # from the call to the first key with Ctrl


def in_front(each: Round) -> str:
    """What is wrong when letters were typed into the window in front, or nothing."""
    if "Ctrl+X" in each.keys:
        return f"a letter joined the borrowed Ctrl: {each.keys[:12]}, the text is {each.text!r}"
    if "Ctrl+A" in each.keys:
        return f"the driver borrowed Ctrl in front: {each.keys[:12]}"
    whole = each.before + "x" * each.keys.count("X")
    return "" if each.text == whole else f"the text is {each.text[-60:]!r} and not {whole[-60:]!r}; the driver says {each.answer[:200]!r}"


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
        self._text = "start"
        self.find()

    def find(self) -> None:
        """Before each round: the driver can begin a new session after a person's key stopped it, and its numbers end with the old one."""
        row = until(lambda: next((row for row in self.computer.list_windows(app_name="powershell").windows if row.title == TITLE), None),
                    "the driver does not list the field")
        self.app, self.ref = self.computer.app(row.app_id), row.window_ref

    def bring(self) -> None:
        until(lambda: WindowsShow().bring(self.window) or None, "the field did not come to the front")
        time.sleep(0.5)

    def does(self, act: Callable[[], object], letter_after_s: float | None = None) -> Round:
        self.find()
        typing = threading.Thread(target=types_a_letter, args=(letter_after_s or 0.0,))
        seen, began = len(self._log.read_text(encoding="utf-8-sig").splitlines()), time.perf_counter()
        if letter_after_s is not None:
            typing.start()
        try:
            answer = str(act())
        except Exception as error:  # noqa: BLE001 - the words are judged and printed
            answer = f"error: {error}"
        time.sleep(0.3)  # the letter has been typed by then
        lines = [line.split("|", 2) for line in self._log.read_text(encoding="utf-8-sig").splitlines()[seen:]]
        ctrl = next((float(when) - began for when, key, _ in lines if key.startswith("Ctrl+")), None)
        before, self._text = self._text, lines[-1][2] if lines else self._text
        return Round([key for _, key, _ in lines], before, self._text, answer, ctrl)

    def replace(self) -> object:
        return self.app.element("Field", window=self.ref, fresh=True).type_text(NEW, replace=True)

    def close(self) -> None:
        self._program.kill()
        self.computer.close()


def main() -> int:
    field, failed = Field(), 0
    notepad = subprocess.Popen(["notepad.exe"])
    try:
        time.sleep(2)
        behind = [field.does(field.replace) for _ in range(5)]
        moments = sorted(each.ctrl_after_s for each in behind if each.ctrl_after_s is not None)
        usual_s = moments[len(moments) // 2] if moments else 0.5
        field.bring()
        front = [field.does(field.replace, usual_s + 0.001 * (number - ROUNDS // 3)) for number in range(ROUNDS)]
        for what, wrong in (("at the back", list(map(at_the_back, behind))), ("in front, with a letter typed meanwhile", list(map(in_front, front)))):
            bad = sorted((each for each in wrong if each), key=lambda each: not each.startswith("a letter joined"))
            failed += bool(bad)
            print(f"{'FAIL' if bad else 'PASS'} replacing the text of a field of its own, {what}: {len(wrong) - len(bad)} of {len(wrong)}", *bad[:4], sep="\n    ", flush=True)
        print(f"Ctrl came {usual_s:.3f} s after the call at the back; in front a letter joined it in {sum('Ctrl+X' in each.keys for each in front)} of {ROUNDS} rounds, "
              f"and the driver stopped in {sum('took over' in each.answer for each in front)} for the typed letter", flush=True)
    finally:
        notepad.kill()
        field.close()
    return min(failed, 1)


if __name__ == "__main__":
    raise SystemExit(main())
