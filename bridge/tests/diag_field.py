import subprocess, sys, tempfile, time
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2] / "qa" / "live")]
from openskydive_bridge.foreground import WindowsShow
from tests.live_notepad_keys import types_a_letter
from tests.live_own_field import PROGRAM, TITLE
for extra in ("", " -IgnoreWarnings"):
    folder = Path(tempfile.mkdtemp()); script, log, wrong = folder / "own.ps1", folder / "log.txt", folder / "err.txt"
    script.write_text(PROGRAM.replace("Add-Type -Ref", f"Add-Type{extra} -Ref"), encoding="utf-8"); log.write_text("")
    with wrong.open("w") as errors:
        p = subprocess.Popen(["powershell.exe", "-NoProfile", "-STA", "-ExecutionPolicy", "Bypass", "-File", str(script), str(log)], stderr=errors, stdout=errors)
        time.sleep(12); w = next((w for w, t, _ in WindowsShow()._listed() if t == TITLE), None); print("window", w, WindowsShow().bring(w) if w else None)
        time.sleep(1)
        for _ in range(3): types_a_letter(0.05)
        time.sleep(1); p.kill()
    print("LOG", log.read_text(encoding="utf-8-sig")[:400]); print("ERR", wrong.read_text(errors="replace")[:3000])
