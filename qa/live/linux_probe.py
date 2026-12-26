import ctypes, os, subprocess, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "..", "bridge")]
from computer_use import Computer
from instant_bench import FixtureServer, _find_chrome
LINUX = sys.platform.startswith("linux")
server = FixtureServer(); server.start()
flags = [_find_chrome(), f"--user-data-dir={tempfile.mkdtemp()}", "--no-first-run", "--no-default-browser-check", "--disable-search-engine-choice-screen", "--new-window", "--window-size=900,700"] + (["--no-sandbox"] if LINUX else [])
subprocess.Popen([*flags, server.url("W1", "A")]); time.sleep(5)
subprocess.Popen([*flags, server.url("W2", "T1"), server.url("W2", "T2"), server.url("W2", "T3")]); time.sleep(4)
def front():
    if LINUX:
        return subprocess.run("xdotool getactivewindow getwindowname; xprop -id $(xdotool getactivewindow) WM_CLASS", shell=True, capture_output=True, text=True).stdout.strip()
    u = ctypes.windll.user32; b = ctypes.create_unicode_buffer(300); u.GetWindowTextW(u.GetForegroundWindow(), b, 300); return b.value
c = Computer()
def tried(name, fn):
    mark, t = server.cursor(), time.time()
    try:
        r = fn(); out = str(getattr(r, "text", r))[:900]
    except Exception as e:
        out = f"{type(e).__name__}: {str(e)[:500]}"
    took = time.time() - t; time.sleep(0.7)
    print(f"== {name} {took:.2f}s\n{out}\n-- front: {front()!r}; page: {[(e.win, e.tab, e.kind, e.width) for e in server.since(mark)]}", flush=True)
print("front", front())
if LINUX:
    app = c.app("Google-chrome")
    tried("read", lambda: app.read(view="tree"))
    for key in ("ctrl+tab", "ctrl+shift+tab", "ctrl+minus", "ctrl+0", "pagedown", "ctrl+2", "ctrl+t", "alt+left"):
        tried("window=1 " + key, lambda: app.press_key(key, window=1))
        tried("read", lambda: app.read(view="tree"))
else:
    cat = c.list_windows(app_name="chrome"); print(cat)
    row = [w for w in cat.windows if "W2" in (w.title or "")][0]
    app = c.app(row.app_id)
    for key in ("ctrl+tab", "ctrl+-", "ctrl+0", "ctrl+2", "f5", "pagedown"):
        tried("directed, no look " + key, lambda: app.press_key(key, window=row.window_ref, observe="none"))
        tried("directed " + key, lambda: app.press_key(key, window=row.window_ref))
    tried("read", lambda: app.read(view="tree", window=row.window_ref))
    for key in ("ctrl+tab", "ctrl+-", "ctrl+0", "f5"):
        tried("after a read " + key, lambda: app.press_key(key, window=row.window_ref))
    for key in ("ctrl+tab", "ctrl+-", "ctrl+0"):
        tried("to the front " + key, lambda: c.press_key(key))
