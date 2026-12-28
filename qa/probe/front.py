import subprocess, sys, tempfile, time
from pathlib import Path
from openskydive_bridge import instant, mac_frames, mac_window
from openskydive_bridge.foreground import MacForeground
def show(tag):
    state = instant._mac_nsworkspace_front()
    print(tag, "| nsworkspace", state, "| lsappinfo", MacForeground().front(), "| window", instant._mac_front_window(state[1]) if state else None,
          "| of lsappinfo", instant._mac_front_window(MacForeground().front()), "| displays", mac_frames.displays(), "| desk", mac_window.Desk().front(), flush=True)
early = "early" in sys.argv
if early: show("before")
note = Path(tempfile.mkdtemp()) / "note.txt"; note.write_text("x")
for args in (["-a", "TextEdit", str(note)], ["-a", "Calculator"], ["-n", "-a", "TextEdit", str(note), "--args", "-AppleLanguages", "(zh-Hans)"]):
    subprocess.run(["open", *args], check=True)
    for wait in range(4):
        time.sleep(1); show(f"{args[:3]} {wait}")
