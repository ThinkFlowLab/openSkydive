"""Can a letter come between the events of one SendInput batch? With and without a low-level keyboard hook. Trial only, Windows."""
import ctypes, json, random, subprocess, sys, tempfile, threading, time
from ctypes import wintypes as w
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2] / "qa" / "live")]
user32, kernel32 = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
LRESULT = ctypes.c_ssize_t
user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]; user32.DefWindowProcW.restype = LRESULT
user32.CallNextHookEx.argtypes = [w.HANDLE, ctypes.c_int, w.WPARAM, w.LPARAM]; user32.CallNextHookEx.restype = LRESULT
FREQUENCY = ctypes.c_longlong(); kernel32.QueryPerformanceFrequency(ctypes.byref(FREQUENCY))

def now() -> float:
    count = ctypes.c_longlong(); kernel32.QueryPerformanceCounter(ctypes.byref(count)); return count.value * 1000 / FREQUENCY.value  # ms

class KEY(ctypes.Structure): _fields_ = [("vk", w.WORD), ("scan", w.WORD), ("flags", w.DWORD), ("time", w.DWORD), ("extra", ctypes.c_size_t)]
class MOUSE(ctypes.Structure): _fields_ = [("x", w.LONG), ("y", w.LONG), ("d", w.DWORD), ("f", w.DWORD), ("t", w.DWORD), ("e", ctypes.c_size_t)]
class U(ctypes.Union): _fields_ = [("key", KEY), ("mouse", MOUSE)]
class INPUT(ctypes.Structure): _anonymous_ = ("u",); _fields_ = [("type", w.DWORD), ("u", U)]

def batch(*events: tuple[int, int]) -> int:
    many = (INPUT * len(events))(*[INPUT(1, U(key=KEY(vk, 0, flags, 0, 0))) for vk, flags in events])
    return user32.SendInput(len(events), many, ctypes.sizeof(INPUT))

CHORD = ((0x11, 0), (0x53, 0), (0x53, 2), (0x11, 2))  # the driver sends ctrl+s so: four events in one call

def typist() -> None:
    for line in sys.stdin:
        at = float(line)
        while at - now() > 3: time.sleep(0.001)
        while now() < at: pass
        a = now(); user32.keybd_event(0x58, 0x2D, 0, 0); user32.keybd_event(0x58, 0x2D, 2, 0)
        print(a, now(), flush=True)

def hook() -> None:
    kind = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, w.WPARAM, w.LPARAM)
    note = kind(lambda code, message, key: user32.CallNextHookEx(None, code, message, key))
    user32.SetWindowsHookExW.argtypes = [ctypes.c_int, kind, w.HINSTANCE, w.DWORD]; user32.SetWindowsHookExW.restype = w.HANDLE
    print("ready" if user32.SetWindowsHookExW(13, note, None, 0) else "no hook", flush=True)
    message = w.MSG()
    while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0: pass

class HEADER(ctypes.Structure): _fields_ = [("type", w.DWORD), ("size", w.DWORD), ("device", w.HANDLE), ("wparam", w.WPARAM)]
class RAWKEY(ctypes.Structure): _fields_ = [("header", HEADER), ("make", w.USHORT), ("flags", w.USHORT), ("reserved", w.USHORT), ("vk", w.USHORT), ("message", w.UINT), ("extra", w.ULONG)]
class DEVICE(ctypes.Structure): _fields_ = [("page", w.USHORT), ("usage", w.USHORT), ("flags", w.DWORD), ("window", w.HWND)]

def recorder() -> None:
    """All key events in the order of the system's input, by raw input: no hook."""
    seen, kind = [], ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    user32.GetRawInputData.argtypes = [w.HANDLE, w.UINT, ctypes.c_void_p, ctypes.POINTER(w.UINT), w.UINT]
    def proc(window, message, wp, lp):
        if message == 0xFF:
            raw, size = RAWKEY(), w.UINT(ctypes.sizeof(RAWKEY))
            if user32.GetRawInputData(lp, 0x10000003, ctypes.byref(raw), ctypes.byref(size), ctypes.sizeof(HEADER)) > 0 and raw.header.type == 1:
                seen.append((round(now(), 3), raw.vk, "up" if raw.flags & 1 else "down", "injected" if not raw.header.device else "device"))
        return user32.DefWindowProcW(window, message, wp, lp)
    keep = kind(proc)
    class CLASS(ctypes.Structure): _fields_ = [("style", w.UINT), ("proc", kind), ("a", ctypes.c_int), ("b", ctypes.c_int), ("instance", w.HINSTANCE), ("icon", w.HANDLE), ("cursor", w.HANDLE), ("brush", w.HANDLE), ("menu", w.LPCWSTR), ("name", w.LPCWSTR)]
    def pump():
        c = CLASS(proc=keep, name="trial-raw"); user32.RegisterClassW(ctypes.byref(c))
        user32.CreateWindowExW.restype = w.HWND; user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD] + [ctypes.c_int] * 4 + [w.HWND, w.HANDLE, w.HINSTANCE, ctypes.c_void_p]
        window = user32.CreateWindowExW(0, "trial-raw", "", 0, 0, 0, 0, 0, w.HWND(-3), None, None, None)
        good = user32.RegisterRawInputDevices(ctypes.byref(DEVICE(1, 6, 0x100, window)), 1, ctypes.sizeof(DEVICE))
        print("ready" if window and good else f"no raw input {ctypes.get_last_error()}", flush=True)
        message = w.MSG()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0: user32.DispatchMessageW(ctypes.byref(message))
    threading.Thread(target=pump, daemon=True).start()
    for _ in sys.stdin:
        out, seen[:] = list(seen), []; print(json.dumps(out), flush=True)

def helper(name: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-u", __file__, name], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

def ask(process: subprocess.Popen, line: str) -> str:
    process.stdin.write(line + "\n"); process.stdin.flush(); return process.stdout.readline().strip()

def title_of(window: int) -> str:
    text = ctypes.create_unicode_buffer(512); user32.GetWindowTextW(w.HWND(window), text, 512); return text.value

PAGE = """<!doctype html><meta charset="utf-8"><title>T:|</title><textarea autofocus></textarea><script>
let log = ''; const show = () => { document.title = 'T:' + log + '|' + document.querySelector('textarea').value + '|'; };
addEventListener('keydown', e => { const k = e.key.toLowerCase(); if (e.ctrlKey && k !== 'control') e.preventDefault();
  log += k === 'control' ? '(' : k === 'x' ? (e.ctrlKey ? 'X' : 'x') : k === 's' ? (e.ctrlKey ? 'S' : 's') : '?'; show(); }, true);
addEventListener('keyup', e => { if (e.key === 'Control') { log += ')'; show(); } }, true); addEventListener('input', show);
addEventListener('dblclick', () => {}); setInterval(() => { if (log.length > 60) { log = ''; } show(); }, 30);
</script>"""

class Browser:
    def __init__(self, name: str) -> None:
        from browser_keys import FLAGS, PROGRAMS
        folder = Path(tempfile.mkdtemp()); (folder / "p.html").write_text(PAGE, encoding="utf-8")
        self.name, self.process = name, subprocess.Popen([PROGRAMS[name], f"--user-data-dir={folder / 'profile'}", *FLAGS, "--new-window", (folder / "p.html").as_uri()])
        self.window = wait(lambda: next((x for x, t, _ in shown() if t.startswith("T:")), None)); time.sleep(3)
    def state(self): log, _, rest = title_of(self.window)[2:].partition("|"); return log, rest.partition("|")[0]
    def before(self): self.log, self.text = self.state(); return self.log
    def judge(self):
        log, text = self.state(); new = log[len(self.log):] if log.startswith(self.log) else log
        return ("fine" if new.count("S") == 1 and new.count("x") == 1 and "X" not in new and "s" not in new else "JOINED" if "X" in new else "PLAIN S" if "s" in new else "LOST"), new
    def close(self): self.process.kill()

class Notepad:
    name = "notepad"
    def __init__(self) -> None:
        self.file = Path(tempfile.mkdtemp()) / "trial-batch.txt"; self.file.write_text("whole", encoding="utf-8")
        self.process = subprocess.Popen(["notepad.exe", str(self.file)]); self.window = wait(lambda: next((x for x, t, _ in shown() if "trial-batch" in t), None)); time.sleep(1)
        self.edit = user32.FindWindowExW(w.HWND(self.window), None, "Edit", None); user32.SendMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, ctypes.c_void_p]
    def text(self): words = ctypes.create_unicode_buffer(256); user32.SendMessageW(self.edit, 0x0D, 256, words); return words.value
    def before(self): user32.SendMessageW(self.edit, 0x0C, 0, ctypes.c_wchar_p("whole")); user32.SendMessageW(self.edit, 0xB1, 0, ctypes.c_void_p(-1)); return self.text()
    def judge(self):  # all is selected: a plain x replaces it, Ctrl+X cuts it
        text = self.text(); return ("fine" if text == "x" else "JOINED" if text == "" else "LOST" if text == "whole" else "OTHER"), text
    def close(self): self.process.kill()

def shown():
    from openskydive_bridge.foreground import WindowsShow
    return WindowsShow()._listed()

def wait(found):
    end = time.monotonic() + 60
    while (value := found()) is None:
        if time.monotonic() > end: raise SystemExit("a window did not open")
        time.sleep(0.3)
    return value

NAMES = {0x11: "Ctrl", 0xA2: "Ctrl", 0x53: "S", 0x58: "X"}

def rounds(program, hooked: bool, times: int) -> None:
    from openskydive_bridge.foreground import WindowsShow
    letters, raw = helper("typist"), helper("recorder"); print("recorder", raw.stdout.readline().strip(), flush=True)
    hooks = helper("hook") if hooked else None
    if hooks: print("hook", hooks.stdout.readline().strip(), flush=True)
    WindowsShow().bring(program.window); time.sleep(0.5); ask(raw, "")
    results, between, shown_wrong, lasted, late = {}, 0, 0, [], 0
    for number in range(times):
        program.before(); at = now() + 8; aim = random.uniform(-0.6, 1.0)
        letters.stdin.write(f"{at + aim}\n"); letters.stdin.flush()
        while now() < at: pass
        a = now(); accepted = batch(*CHORD); b = now(); lasted.append(b - a)
        typed = letters.stdout.readline().split(); time.sleep(0.035); result, detail = program.judge()
        if result != "fine":
            time.sleep(1); again = program.judge(); late += again[0] == "fine"
            if again[0] == "fine": result = "fine, read too early"
        order = json.loads(ask(raw, "")); names = [f"{NAMES.get(k, k)} {way}" for _, k, way, _ in order]
        try: inside = names.index("Ctrl down") < names.index("X down") < names.index("Ctrl up")
        except ValueError: inside = False
        between += inside; results[result] = results.get(result, 0) + 1
        if (result != "fine" or inside) and shown_wrong < 12:
            shown_wrong += 1; base = order[0][0] if order else 0
            print(f"  {program.name} hook={hooked} round {number}: {result} {detail!r}; batch {a - base:.3f} to {b - base:.3f} accepted {accepted}; letter {float(typed[0]) - base:.3f} to {float(typed[1]) - base:.3f};",
                  " ".join(f"{NAMES.get(k, k)}-{way}@{t - base:.3f}/{kind}" for t, k, way, kind in order), flush=True)
    lasted.sort()
    print(f"RESULT {program.name} hook={hooked}: {results}; the letter was between Ctrl down and Ctrl up {between} of {times} times; SendInput took {lasted[len(lasted) // 2]:.3f} ms (median), {lasted[-1]:.3f} at most; read too early {late}", flush=True)
    for each in (letters, raw, hooks):
        if each: each.kill()

if __name__ == "__main__":
    if len(sys.argv) > 1: {"typist": typist, "hook": hook, "recorder": recorder}[sys.argv[1]](); raise SystemExit
    for make in (Notepad, lambda: Browser("chrome"), lambda: Browser("msedge")):
        program = make()
        try:
            for hooked in (False, True, False, True): rounds(program, hooked, 300)
        except Exception as error: print("FAILED", program.name, repr(error)[:300], flush=True)
        finally: program.close()
