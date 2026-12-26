"""Temporary: what happens to a shortcut while Ctrl is marked: a typed letter, a stuck app, an empty clipboard."""
import collections, ctypes, json, random, subprocess, sys, tempfile, threading, time
from ctypes import wintypes
from pathlib import Path
import browser_keys as bk
from browser_keys import ACTS, Clock, Desk, SETTLES_IN_S, commands, held_key, of_windows, places, WindowsShow
from win_clipboard import TEXT, text

U = ctypes.WinDLL("user32")
U.SendMessageW.argtypes = [wintypes.HWND, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
U.SendMessageW.restype = ctypes.c_ssize_t
CHILD = r'''
import sys, time, tkinter
root = tkinter.Tk(); root.title("stuck window"); root.geometry("300x200+50+50")
box = tkinter.Text(root); box.pack(); box.focus_force()
def key(event):
    print(f"KEY {event.keysym} {int(bool(event.state & 4))} {time.time():.3f}", flush=True)
    return "break"
root.bind_all("<KeyPress>", key); box.bind("<KeyPress>", key)
import threading
def orders():
    for line in sys.stdin:
        root.after(0, lambda s=float(line): (print(f"STUCK {s} {time.time():.3f}", flush=True), time.sleep(s), print(f"FREE {time.time():.3f}", flush=True)))
threading.Thread(target=orders, daemon=True).start()
root.mainloop()
'''
LOGS = """<!doctype html><meta charset="utf-8"><textarea autofocus aria-label="Field">start</textarea><script>
const box = document.querySelector('textarea'), seen = {}; box.focus();
const show = () => { document.title = 'A: ' + JSON.stringify(seen) + '|'; };
addEventListener('keydown', e => { const k = (e.ctrlKey ? 'ctrl+' : '') + e.key.toLowerCase(); seen[k] = (seen[k] || 0) + 1; e.preventDefault(); show(); }, true);
const busy = Number(location.hash.slice(1).split('-')[1] || 0);
if (busy) setInterval(() => { const until = performance.now() + busy; while (performance.now() < until); }, busy * 2 + 300);
show();
</script>"""


def said(*what): print(*what, flush=True)


def titles():
    found = []
    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, ctypes.c_void_p)
    def each(h, _):
        t = ctypes.create_unicode_buffer(500); U.GetWindowTextW(h, t, 500)
        if U.IsWindowVisible(h): found.append((h, t.value))
        return True
    U.EnumWindows(each, None)
    return found


def counts():
    for _, t in titles():
        if t.startswith("A: {"): return collections.Counter(json.loads(t[3:t.rindex("|")]))
    return collections.Counter()


def tap(code):
    U.keybd_event(code, 0, 0, 0); time.sleep(0.02); U.keybd_event(code, 0, 2, 0)


def asked(call):
    began = time.perf_counter()
    try: out = "sent"; answer = str(call())
    except Exception as error: answer = str(error); out = "refused" if "Effect: none" in answer else "error"
    return out, answer, time.perf_counter() - began


def marks():
    """How long the mark lasted, in the trial driver."""
    log = Path(tempfile.gettempdir()) / "mark.txt"
    if log.exists():
        found = sorted(map(float, log.read_text().split())); log.unlink()
        said(f"MARKED {len(found)} times, ms: median {found[len(found) // 2]}, 95% {found[int(len(found) * .95)]}, longest {found[-1]}")


def typed(label, press, rounds, joined):
    """An x at a random moment of the call."""
    took = sorted(asked(press)[2] for _ in range(5))[2]
    outs, whys, joins, at = collections.Counter(), collections.Counter(), 0, []
    for _ in range(rounds):
        was, wait = joined(), random.uniform(0, took)
        typing = threading.Thread(target=lambda: (time.sleep(wait), tap(0x58)))
        typing.start(); out, answer, _ = asked(press); typing.join(); time.sleep(0.12)
        outs[out] += 1
        if out != "sent": whys[" ".join(answer.splitlines()[0].split(": ")[-1].split())[:110]] += 1
        if joined() != was: joins += 1; at.append(round(wait * 1000))
    said(f"TYPED {label}: joined {joins} of {rounds}, {dict(outs)}, call takes {took * 1000:.0f} ms, typed at {sorted(at)}; {dict(whys.most_common(4))}")
    marks()


def browser(which, computer):
    folder = Path(tempfile.mkdtemp())
    first, second = commands(which, folder)
    log = folder / "log.html"; log.write_text(LOGS, encoding="utf-8")
    note = subprocess.Popen(["notepad.exe"])
    opened = [note, subprocess.Popen(first)]
    desk = Desk(which, computer, of_windows(), WindowsShow(), held_key, Clock(time.monotonic, time.sleep))
    desk.until(lambda: "A" in desk.rows(), f"{which} did not open")
    front = places(which)[0]
    for label, there in (("empty", {}), ("with text", {TEXT: text("theirs")})):
        good, wrong = 0, collections.Counter()
        for _ in range(20):
            desk.clipboard.put(there)
            with desk.at(front):
                before = desk.fields()["A"]; answer = desk.ask(ACTS["paste"])
            time.sleep(SETTLES_IN_S)
            after = desk.fields()["A"]
            left = desk.clipboard.take((TEXT,))
            if int(after.rpartition("-")[2]) > int(before.rpartition("-")[2]) or after.count("z") > before.count("z"): good += 1
            else: wrong[(before, after, answer[:160])] += 1
            if bool(left) != bool(there): wrong[f"clipboard {left}"] += 1
        said(f"EMPTY {which} clipboard {label}: {good} of 20 arrived", dict(wrong.most_common(3)))
    for busy in (0, 300, 2000):
        opened.append(subprocess.Popen([*first[:-1], f"{log.as_uri()}#A-{busy}"]))
        deadline = time.time() + 30
        while not any(t.startswith("A: {") for _, t in titles()) and time.time() < deadline: time.sleep(0.3)
        time.sleep(1)
        def ref():
            """The page with the log."""
            for row in computer.list_windows(app_name=which).windows:
                if (row.title or "").startswith("A: {"): return row
        row = ref(); 
        if row is None: said("no window", which, busy, titles()); break
        WindowsShow()(which, (row.title,)); time.sleep(0.8)
        app = computer.app(row.app_id)
        if not busy:
            typed(which, lambda: app.press_key("ctrl+a", window=row.window_ref), ROUNDS, lambda: counts()["ctrl+x"])
            said("  page saw", dict(counts()))
        else:
            outs = collections.Counter()
            for _ in range(30):
                out, answer, _ = asked(lambda: app.press_key("ctrl+enter", window=row.window_ref)); outs[out] += 1
                time.sleep(random.uniform(0.1, 0.6))
            time.sleep(busy / 1000 * 2)
            said(f"BUSY {which} page stuck for {busy} ms: {dict(outs)}, page saw {dict(counts())}")
        for h, t in titles():
            if t.startswith("A: {"): U.PostMessageW(h, 0x10, 0, 0)
        time.sleep(2)
    for each in opened: each.kill()


def notepad(computer):
    note = Path(tempfile.mkdtemp()) / "note.txt"; note.write_text("abc")
    started = subprocess.Popen(["notepad.exe", str(note)]); time.sleep(4)
    row = computer.list_windows(app_name="notepad").windows[0]
    h = next(h for h, t in titles() if "note" in t and "otepad" in t)
    WindowsShow()("notepad", ()); time.sleep(0.5)
    child = next(filter(None, (U.FindWindowExW(h, None, name, None) for name in ("Edit", "RichEditD2DPT", "NotepadTextBox"))), None)
    said("notepad editor", child, row.title)
    app, board = computer.app(row.app_id), of_windows()
    content = ctypes.create_unicode_buffer("abc")

    def press():
        U.SendMessageW(child, 0x0C, None, ctypes.cast(content, ctypes.c_void_p)); U.SendMessageW(child, 0xB1, None, ctypes.c_void_p(-1))
        return app.press_key("ctrl+a", window=row.window_ref)
    typed("notepad", press, ROUNDS, board.count)
    started.kill()



FORMS = r"""
Add-Type -AssemblyName System.Windows.Forms
$f = New-Object Windows.Forms.Form; $f.Text = "stuck window"; $t = New-Object Windows.Forms.TextBox; $f.Controls.Add($t); $f.KeyPreview = $true
$f.Add_KeyDown({ [Console]::Out.WriteLine("KEY " + $_.KeyCode + " " + [int]$_.Control) ; [Console]::Out.Flush() })
[Windows.Forms.Application]::Run($f)
"""
WPF = r"""
Add-Type -AssemblyName PresentationFramework
$w = New-Object Windows.Window; $w.Title = "stuck window"; $w.Width = 300; $w.Height = 200; $t = New-Object Windows.Controls.TextBox; $w.Content = $t
$w.Add_PreviewKeyDown({ [Console]::Out.WriteLine("KEY " + $_.Key + " " + [int](([Windows.Input.Keyboard]::Modifiers -band 2) -ne 0)); [Console]::Out.Flush() })
$w.Add_Loaded({ $t.Focus() }); $w.ShowDialog()
"""


class App:
    def __init__(self, command, computer):
        self.command, self.computer, self.lines = command, computer, []
        self.open()

    def open(self):
        self.child = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        child, lines = self.child, self.lines
        threading.Thread(target=lambda: [lines.append(line.strip()) for line in child.stdout], daemon=True).start()
        deadline = time.time() + 40; self.row = None
        while self.row is None and time.time() < deadline:
            time.sleep(0.4)
            self.row = next((r for r in self.computer.list_windows().windows if r.title == "stuck window"), None)
        self.app = self.computer.app(self.row.app_id)
        for _ in range(10):
            for h, t in titles():
                if t == "stuck window": WindowsShow().bring(h) if hasattr(WindowsShow, "bring") else U.SetForegroundWindow(h)
            time.sleep(0.3)
            if any(t == "stuck window" and h == U.GetForegroundWindow() for h, t in titles()): break
        time.sleep(0.5)

    def again(self):
        self.child.kill(); time.sleep(0.5); self.computer = Computer(); self.open()

    def keys(self): return [" ".join(line.split()[1:3]) for line in self.lines if line.startswith("KEY")]


def plain(computer, name):
    app = App(["powershell", "-NoProfile", "-STA", "-Command", {"forms": FORMS, "wpf": WPF}[name]], computer)
    for chord in ("ctrl+a", "ctrl+shift+Right", "ctrl+enter"):
        app.lines.clear(); outs = collections.Counter(asked(lambda: app.app.press_key(chord, window=app.row.window_ref))[0] for _ in range(40)); time.sleep(0.5)
        said(f"CHORD {name} {chord}: {dict(outs)}, window saw {dict(collections.Counter(app.keys()))}")
    marks()
    app.lines.clear()
    typed(name, lambda: app.app.press_key("ctrl+a", window=app.row.window_ref), 100, lambda: app.keys().count("X 1"))
    app.child.kill()


def stuck(computer, chord):
    app = App([sys.executable, "-u", "-c", CHILD], computer)
    acts = {"ctrl+enter": lambda: app.app.press_key("ctrl+enter", window=app.row.window_ref), "paste": lambda: app.app.paste("zz", window=app.row.window_ref)}
    act = acts[chord]
    took = sorted(asked(act)[2] for _ in range(7))[3]
    said(f"call takes {took:.2f} s")
    for seconds in (0.0, 0.3, 2.0):
        for when in ("before", "during"):
            outs, keys = collections.Counter(), collections.Counter()
            for number in range(ROUNDS // 2 if when == "during" and seconds else 15):
                app.lines.clear(); wait = 0.0 if when == "before" else random.uniform(0, took)
                def order():
                    time.sleep(wait); app.child.stdin.write(f"{seconds}\n"); app.child.stdin.flush()
                helper = threading.Thread(target=order); helper.start()
                if when == "before": time.sleep(0.03)
                out, answer, t = asked(act); helper.join()
                if out != "sent": out += ": " + " ".join(answer.splitlines()[0].split(": ")[-1].split())[:110]
                time.sleep(seconds + 0.25)
                seen = " + ".join(app.keys())
                keys[seen or "nothing"] += 1; outs[out + " -> " + (seen or "nothing")] += 1
                if out != "sent" and ("expired" in answer or "cleanup" in answer): app.again(); outs["opened again"] += 1
            said(f"STUCK {chord}, for {seconds} s, {when} the call: window saw {dict(keys)}; {dict(outs)}")
    marks()
    if chord == "ctrl+enter":
        app.lines.clear()
        typed("tk window", lambda: app.app.press_key("ctrl+a", window=app.row.window_ref), ROUNDS, lambda: app.keys().count("x 1"))
    app.child.kill()


from computer_use import Computer
which, ROUNDS = sys.argv[1], int(sys.argv[2])
computer = Computer()
{"stuck": lambda c: stuck(c, "ctrl+enter"), "stuckpaste": lambda c: stuck(c, "paste"), "notepad": notepad, "forms": lambda c: plain(c, "forms"),
 "wpf": lambda c: plain(c, "wpf")}.get(which, lambda c: browser(which, c))(computer)
import os; os._exit(0)
