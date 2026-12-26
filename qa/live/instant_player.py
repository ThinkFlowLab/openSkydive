"""A player for instant_computer.py: a page in Chrome that plays a quiet tone and says what it does."""

import http.server
import io
import json
import math
import subprocess
import tempfile
import threading
import wave

from instant_bench import _find_chrome
from instant_pages import _Server, _until

PAGE = """<!doctype html><meta charset="utf-8"><title>Player</title><body style="font:60px sans-serif"><p id="shown"></p>
<audio id="tone" src="/tone.wav" loop autoplay></audio><script>
const tone = document.getElementById('tone'), media = navigator.mediaSession;
let track = 5;
const tell = () => {
  shown.textContent = `${tone.paused ? 'Paused' : 'Playing'}, song ${track}`;
  media.playbackState = tone.paused ? 'paused' : 'playing';
  fetch('/state', {method: 'POST', body: JSON.stringify({playing: !tone.paused, track})});
};
const skip = by => { track += by; media.metadata = new MediaMetadata({title: `Song ${track}`}); tell(); };
media.setActionHandler('play', () => tone.play());
media.setActionHandler('pause', () => tone.pause());
media.setActionHandler('nexttrack', () => skip(1));
media.setActionHandler('previoustrack', () => skip(-1));
tone.onplaying = tone.onpause = tell;
skip(0);
</script></body>"""
RATE, SECONDS = 8000, 30  # Chrome shows no media controls for a sound under five seconds


def tone() -> bytes:
    file = io.BytesIO()
    with wave.open(file, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(1)
        out.setframerate(RATE)
        out.writeframes(bytes(128 + round(20 * math.sin(2 * math.pi * 220 * n / RATE)) for n in range(RATE * SECONDS)))
    return file.getvalue()


class Player:
    def __init__(self, extra: tuple[str, ...]) -> None:
        self._state: dict[str, int | bool] = {}
        pages, player = {"/": ("text/html; charset=utf-8", PAGE.encode()), "/tone.wav": ("audio/wav", tone())}, self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                kind, body = pages.get(self.path, ("text/plain", b""))
                self.send_response(200 if self.path in pages else 404)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self) -> None:
                player._state = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                self.send_response(204)
                self.end_headers()

            def log_message(self, format: str, *args: object) -> None:
                return

        self._server = _Server(("127.0.0.1", 0), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self._folder = tempfile.TemporaryDirectory(prefix="openskydive-player-", ignore_cleanup_errors=True)
        self._process = subprocess.Popen(
            [_find_chrome(), f"--user-data-dir={self._folder.name}", "--no-first-run", "--no-default-browser-check", "--disable-search-engine-choice-screen",
             "--autoplay-policy=no-user-gesture-required", "--window-size=700,500", *extra, f"http://127.0.0.1:{self._server.server_port}/"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            _until(self.playing, "the player did not play")
        except BaseException:
            self.close()
            raise

    def playing(self) -> bool:
        return bool(self._state.get("playing"))

    def track(self) -> int:
        return int(self._state["track"])

    def close(self) -> None:
        self._process.terminate()
        self._process.wait(timeout=10)
        self._server.shutdown()
        self._server.server_close()
        self._folder.cleanup()
