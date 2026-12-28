"""Does a letter typed while the driver replaces a field's text become a shortcut? Windows only."""
import ctypes, json, statistics, subprocess, sys, tempfile, threading, time
from importlib import import_module
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2] / "qa" / "live")]
from browser_keys import FLAGS, PREFERENCES, PROGRAMS
from openskydive_bridge.foreground import WindowsShow

PAGE = """<!doctype html><meta charset="utf-8"><textarea autofocus aria-label="Field">start</textarea><input aria-label="Other" value="other"><script>
const box = document.querySelector('textarea'), n = {a: 0, joined: 0, plain: 0, other: 0};
document.addEventListener('keydown', e => { const k = e.key.toLowerCase();
  if (e.ctrlKey && k === 'a') n.a++; else if (e.ctrlKey && k === 'x') n.joined++; else if (k === 'x') n.plain++; else if (e.ctrlKey && k !== 'control') n.other++; }, true);
let mark = ''; box.focus();
setInterval(() => { document.title = `R: ${n.a},${n.joined},${n.plain},${n.other}|${box.value.slice(0, 20)}|`; }, 20);
</script>"""
press = ctypes.WinDLL("user32").keybd_event

def tap():
    press(0x58, 0x2D, 0, 0); press(0x58, 0x2D, 2, 0)

def main(browser):
    folder = Path(tempfile.mkdtemp()); page, profile = folder / "p.html", folder / "profile"; page.write_text(PAGE, encoding="utf-8"); profile.mkdir()
    if browser == "firefox":
        (profile / "user.js").write_text("".join(f"user_pref({json.dumps(k)}, {json.dumps(v)});\n" for k, v in PREFERENCES.items()))
        command = [PROGRAMS[browser], "-profile", str(profile), "-new-window", page.as_uri()]
    else:
        command = [PROGRAMS[browser], f"--user-data-dir={profile}", *FLAGS, "--new-window", page.as_uri()]
    process = subprocess.Popen(command); computer = import_module("computer_use").Computer(); show = WindowsShow()
    def row():
        return next((r for r in computer.list_windows(app_name=browser).windows if (r.title or "").startswith("R: ")), None)
    def counts():
        time.sleep(0.15); title = row().title; return [int(x) for x in title[3:].split("|")[0].split(",")], title.split("|")[1]
    end = time.monotonic() + 60
    while row() is None and time.monotonic() < end: time.sleep(0.5)
    window = next(w for w, t, p in show._listed() if t.startswith("R: "))
    show.bring(window); time.sleep(3)
    r = row(); app = computer.app(r.app_id)
    def replace(text):
        began = time.perf_counter()
        try: answer = str(app.element("Field", window=r.window_ref, fresh=True).type_text(text, replace=True))
        except Exception as error: answer = f"error: {error}"
        return time.perf_counter() - began, answer
    took, answers = [], {}
    base = counts()[0]
    for _ in range(5):
        t, a = replace("quiet"); took.append(t)
    quiet = counts(); print(browser, "quiet rounds: counts a,joined,plain,other", base, "->", quiet, "took", round(statistics.median(took), 3), a[:300].replace("\n", " "), flush=True)
    usual, joined = statistics.median(took), 0
    for number in range(120):
        before = counts()[0]
        def types(delay=usual * number / 100):
            time.sleep(delay)
            for _ in range(6): tap(); time.sleep(0.002)
        beside = threading.Thread(target=types); beside.start(); _, a = replace("new"); beside.join()
        now, value = counts(); answers[a[:90].replace("\n", " ")] = answers.get(a[:90].replace("\n", " "), 0) + 1
        if now[1] > before[1] or now[3] > before[3]:
            joined += 1; print("  JOINED round", number, before, now, repr(value), a[:200].replace("\n", " "), flush=True)
    print(browser, "rounds 120, with a joined letter:", joined, "totals", counts(), flush=True)
    for a, n in sorted(answers.items(), key=lambda i: -i[1])[:5]: print("   ", n, a, flush=True)
    computer.close(); process.kill()

for name in sys.argv[1:]:
    try: main(name)
    except Exception as error: print(name, "failed:", repr(error)[:300], flush=True)
