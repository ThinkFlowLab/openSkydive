"""How long do 500 characters take in a window in front: typed, and pasted? Trial only: it measures."""
import sys, time
from pathlib import Path
sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parents[2] / "qa" / "live")]
from browser_keys import allow, lost
from tests.live_front_paste import Browser
from win_clipboard import of_windows

LINE = "The quick brown fox jumps over the lazy dog. "
TEXTS = {"500 characters in one line": (LINE * 12)[:500], "500 characters in ten lines": "\n".join((LINE * 2)[:49] for _ in range(10))}
for name in ("chrome", "msedge", "firefox"):
    place = Browser(name)
    try:
        for what, words in TEXTS.items():
            for way in ("type_text", "paste"):
                for number in range(3):
                    row, (before, _) = place._row(), place._shows(); app = place._computer.app(row.app_id); began = time.time(); said = "sent"
                    try:
                        if way == "paste":
                            with allow("paste"): app.paste(words, window=row.window_ref)
                        else: app.type_text(words, window=row.window_ref)
                    except Exception as error: said = f"error: {error}".replace("\n", " ")[:200]
                    took = time.time() - began; time.sleep(1); now, tail = place._shows()
                    print(f"RESULT {name}, {what}, {way}: {took:.2f} s, {now[4] - before[4]} of {len(words)} characters arrived; {said}", flush=True)
    except BaseException as error: print("FAILED", name, repr(error)[:300], flush=True)
    finally: place.close()
