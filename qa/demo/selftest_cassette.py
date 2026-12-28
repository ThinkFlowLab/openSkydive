"""Loopback only. Run with the bridge dev environment."""
import base64
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

from PIL import Image, ImageColor, ImageOps

import model_proxy
import demo_platform
import run_cassettes
import run_demo
from types import SimpleNamespace
from openskydive_bridge.window_frames import RULERS
from cassette import BLANK, browser_id, is_blank, clean_reply, Tape, fingerprint, replay_handler, RERECORD

REQ = dict(model="fixture", messages=[dict(role="system", content="synthetic prompt")],
           tools=[dict(function=dict(description="choose a fruit", parameters={"type": "object"}))])


@contextmanager
def serve(handler):
    with model_proxy.S(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield f"127.0.0.1:{server.server_port}"
        finally:
            server.shutdown()
            thread.join()


def post(addr, req):
    conn = http.client.HTTPConnection(addr, timeout=3)
    try:
        conn.request("POST", "/api/v1/chat/completions", json.dumps(req))
        res = conn.getresponse()
        return res.status, res.getheader("Content-Type"), res.read()
    finally:
        conn.close()


class Upstream(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        stream = json.loads(self.rfile.read(int(self.headers["Content-Length"]))).get("stream")
        data = b'{"model":"fixture","choices":[]}'
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
        self.end_headers()
        self.wfile.write(b"data: " + data + b"\n\ndata: [DONE]\n\n" if stream else data)


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "calc.jsonl"

    def test_roundtrip(self):
        requests = [REQ, dict(REQ, stream=True)]
        tape = Tape(self.path, record=True)
        with serve(Upstream) as target, patch.dict(os.environ, DEMO_PROXY_TEST_UPSTREAM=target), \
                patch.object(model_proxy, "TEST_UPSTREAM", os.environ["DEMO_PROXY_TEST_UPSTREAM"]), \
                serve(model_proxy.handler("fixture", None, self.path.with_suffix(".log"), tape=tape)) as proxy:
            expected = [post(proxy, req) for req in requests]
        tape.finish()
        self.assertNotIn("synthetic prompt", self.path.read_text())
        self.assertIn(b"data: [DONE]", expected[1][2])
        tape = Tape(self.path)
        with serve(replay_handler(tape)) as proxy:
            cleaned = [(code, ct, clean_reply(body.decode(), "event-stream" in ct).encode())
                       for code, ct, body in expected]
            self.assertEqual([post(proxy, req) for req in requests], cleaned)
            tape.finish()
            self.assertEqual(post(proxy, REQ)[0], 400)
            with self.assertRaisesRegex(ValueError, RERECORD):
                tape.finish()

    def test_changed_or_missing_requests(self):
        tape = Tape(self.path, record=True)
        tape.capture(REQ, b"{}", "application/json")
        tape.finish()
        tape = Tape(self.path)
        with self.assertRaisesRegex(ValueError, RERECORD):
            tape.finish()
        with serve(replay_handler(tape)) as proxy:
            status, _, body = post(proxy, dict(REQ, tools=[]))
            self.assertEqual(status, 400)
            self.assertIn(RERECORD, json.loads(body)["error"]["message"])
            self.assertEqual(post(proxy, REQ)[0], 400)
        self.assertNotEqual(fingerprint(REQ), fingerprint(dict(REQ, messages=[])))

    def test_linux_instance_selector(self):
        def read(instance, label):
            text = f"computer.app('application:{instance}').read(window=0).\n1 button {label}"
            return fingerprint(dict(REQ, messages=[dict(role="tool", content=text)]))
        self.assertEqual(read("a" * 32, "AC"), read("b" * 32, "AC"))
        self.assertNotEqual(read("a" * 32, "AC"), read("a" * 32, "Delete"))
        self.assertNotEqual(read("a" * 32, "AC"), read("not-an-id", "AC"))

    def test_only_the_id_and_clocks_of_a_held_drag_may_differ(self):
        held = dict(gestureId="238eb0c0-6ce2-4533-9583-e07d649d1749", state="holding", remainingMs=59199,
                    timeoutMs=60000, endReason=None, position=dict(x=510, y=866), sampledAtUptimeMs=11113826381.95452)
        rerun = dict(gestureId="9a95884b-a887-46c4-a89f-c4c3381f6385", remainingMs=58, sampledAtUptimeMs=42)
        for write in (json.dumps, repr):  # both are in the driver's answer
            def drag(role="tool", **changed):
                text = f"Drag feedback: {write({**held, **changed})}"
                return fingerprint(dict(REQ, messages=[dict(role=role, content=text)]))
            self.assertEqual(drag(), drag(**rerun))
            for changed in (dict(state="ended"), dict(timeoutMs=59199), dict(endReason="timeout"),
                            dict(position=dict(x=511, y=866)), dict(gestureId="none"), dict(remainingMs=None),
                            dict(sampledAtUptimeMs=None), dict(otherMs=1)):
                self.assertNotEqual(drag(), drag(**changed), changed)
            for name, value in rerun.items():  # only in the driver's words
                self.assertNotEqual(drag("user"), drag("user", **{name: value}), name)

    def test_only_the_times_of_a_plan_step_may_differ(self):
        def plan(run=1212, check=0, role="tool", step="1. Press AC", said="ok: the app changed", unit="ms"):
            text = f"{step} -> {said} (run {run} ms, check {check} {unit})\nstep 2 was not run"
            return fingerprint(dict(REQ, messages=[dict(role=role, content=text)]))
        for said in ("ok: the app changed", "sent, not verified"):
            self.assertEqual(plan(said=said), plan(said=said, run=1341, check=27))
        for changed in (dict(step="1. Press 1"), dict(step="2. Press AC"), dict(said="ok: checked"), dict(said="sent, not verified"),
                        dict(run="no"), dict(unit="s")):
            self.assertNotEqual(plan(), plan(**changed), changed)
        self.assertNotEqual(plan(role="user"), plan(role="user", run=1341))  # only in the tool's words

    def test_a_picture_is_compared_by_its_order_and_not_by_the_count_of_driver_calls(self):
        def seen(*pictures, role="tool", line="Image {}"):
            messages = []
            for told, shown in pictures:
                caption = self.screenshot(self.window("red", (1, 2)))["messages"][0]["content"]
                caption = [dict(type="text", text=f"Image loaded from mcp: Image {shown}\nWindow reference: 0"), *caption]
                messages += [dict(role=role, content=f"Window 0\n\n{line.format(told)}\nImage: window 1x2 px"),
                             dict(role="user", content=caption)]
            return fingerprint(dict(REQ, messages=messages))
        run = seen(("4.1", "4.1"), ("13.1", "13.1"))
        self.assertEqual(run, seen(("4.1", "4.1"), ("11.1", "11.1")))
        for other in ([("4.1", "4.1")], [("4.1", "4.1"), ("4.1", "4.1")], [("4.1", "4.1"), ("13.1", "4.1")],
                      [("4.1", "4.1"), ("13.2", "13.2")], [("4.1", "13.1"), ("13.1", "4.1")]):
            self.assertNotEqual(run, seen(*other), other)
        for kept in (dict(role="user"), dict(line="the page says Image {}"), dict(line="Image {} of the page")):
            self.assertNotEqual(seen(("4.1", "4.1"), **kept), seen(("5.1", "5.1"), **kept), kept)

    def test_remove_service_metadata(self):
        message = dict(content="visible", reasoning_details=[dict(signature="opaque")],
                       tool_calls=[dict(id="external", function=dict(name="read", arguments="{}"))])
        raw = json.dumps(dict(id="external", choices=[dict(message=message)]))
        result = clean_reply(raw, False)
        self.assertNotIn("opaque", result)
        self.assertNotIn("external", result)
        kept = json.loads(result)["choices"][0]["message"]
        self.assertEqual(kept["content"], "visible")
        self.assertEqual(kept["tool_calls"][0]["function"], message["tool_calls"][0]["function"])

    def test_window_selector(self):
        def header(app, char):
            return f"""Window 0: "Chrome", App: "{app}"; computer.app('application:{char * 32}').read(window=0)."""
        def request(text):
            return {"messages": [{"role": "tool", "content": text}]}
        chrome = header("Google Chrome for Testing", "a")
        self.assertEqual(browser_id(request(chrome)), "application:" + "a" * 32)
        with self.assertRaises(ValueError):
            browser_id(request(header("Calculator", "a") + "\nbody: Google Chrome for Testing"))
        with self.assertRaises(ValueError):
            browser_id(request(chrome + "\n" + header("Google Chrome for Testing", "b")))
        user = {"role": "user", "content": chrome}
        other = dict(user, content=header("Google Chrome for Testing", "b"))
        self.assertNotEqual(fingerprint({"messages": [user]}), fingerprint({"messages": [other]}))
        self.assertNotEqual(fingerprint(request(chrome.replace("Window 0", "Window 1"))),
                            fingerprint(request(chrome)))

    def test_wait_for_one_stable_demo_window(self):
        def app(name, *titles):
            return SimpleNamespace(display_name=name, visible_window_count=len(titles),
                                   window_titles=titles, is_running=True)
        portal = app("xdg-desktop-portal-gtk")
        chrome = app("Google Chrome for Testing", "inbox")
        ready = [portal, chrome]
        reads = iter([[chrome, portal], [portal, app("Google Chrome for Testing", "Loading")],
                      ready, [portal, chrome, app("Other")], ready, ready])
        with patch.object(demo_platform.time, "sleep"):
            demo_platform.wait_for_apps(lambda: next(reads), "inbox", attempts=6)
            self.assertEqual(list(reads), [])
            with self.assertRaises(RuntimeError):
                demo_platform.wait_for_apps(lambda: [chrome, portal], "inbox", attempts=2)

    def screenshot(self, picture, count=1):
        buf = io.BytesIO()
        picture.save(buf, "PNG")
        url = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
        return dict(REQ, messages=[dict(role="user", content=[dict(type="image_url", image_url={"url": url})] * count)])

    def window(self, color, size):
        picture = Image.new("RGB", size, color)
        picture.putpixel((0, 0), ImageColor.getrgb("gray"))
        return picture

    def test_images(self):
        def digest(color, size, count=1):
            return fingerprint(self.screenshot(self.window(color, size), count))
        self.assertEqual(digest("red", (1, 2)), digest("blue", (1, 2)))
        self.assertNotEqual(digest("red", (1, 2)), digest("red", (2, 1)))
        self.assertNotEqual(digest("red", (1, 2)), digest("red", (1, 2), 2))

    def test_a_blank_screenshot_stops_the_replay_and_the_recording(self):
        size = (200, 100)
        # The driver draws its rulers beside a window that it could not capture too.
        rulers = ImageOps.expand(Image.new("RGB", size, "black"), (0, 0, *RULERS), "white")
        tape = Tape(self.path, record=True)
        tape.capture(self.screenshot(self.window("black", size)), b"{}", "application/json")
        tape.finish()
        for blank in (Image.new("RGB", size, "black"), Image.new("RGBA", size, "white"), rulers):
            tape = Tape(self.path)
            self.assertIsNone(tape.next(self.screenshot(blank)))
            self.assertIsNone(tape.next(self.screenshot(self.window("black", size))))  # the first reason stays
            with self.assertRaisesRegex(ValueError, BLANK + r".*request 1\)"):
                tape.finish()
            tape = Tape(self.path, record=True)
            tape.capture(self.screenshot(blank), b"{}", "application/json")
            with self.assertRaisesRegex(ValueError, BLANK):
                tape.finish()
        tape = Tape(self.path)
        self.assertIsNotNone(tape.next(self.screenshot(self.window("black", size))))
        tape.finish()

    def test_a_picture_with_no_room_for_the_rulers_is_judged_whole(self):
        wide, tall = RULERS
        for size in (RULERS, (wide, 500), (500, tall)):
            self.assertTrue(is_blank(Image.new("RGB", size, "black")))
            self.assertFalse(is_blank(self.window("black", size)))

    def test_one_pixel_of_window_beside_the_rulers_is_judged_without_them(self):
        framed = ImageOps.expand(Image.new("RGB", (1, 1), "black"), (0, 0, *RULERS), "white")
        self.assertEqual(framed.size, (65, 39))
        self.assertTrue(is_blank(framed))

    def test_the_demos_are_recorded_with_the_default_model_and_another_default_asks_for_new_recordings(self):
        for item in run_cassettes.ITEMS:
            run_cassettes.check_model(item, Tape(run_cassettes.FOLDER / f"{item}.jsonl").rows)
        with patch.object(run_cassettes, "DEFAULT_MODEL", "maker/next"), patch.object(
                run_cassettes.subprocess, "run") as worker:
            with self.assertRaisesRegex(SystemExit, RERECORD):
                run_cassettes.run("calc", False)
        worker.assert_not_called()

    def test_the_agent_runs_the_default_model_and_only_recording_has_an_upstream(self):
        for record, upstreams in ((False, []), (True, [run_cassettes.DEFAULT_MODEL])):
            with patch.dict(os.environ, {run_demo.KEY_VARIABLE: "k"}), patch.object(
                    run_cassettes.subprocess, "run", side_effect=InterruptedError) as worker, patch.object(
                    model_proxy, "handler", wraps=model_proxy.handler) as upstream:
                with self.assertRaises(InterruptedError):
                    run_cassettes.run("calc", record)
            self.assertEqual(worker.call_args.kwargs["env"]["OPENSKYDIVE_MODEL"], run_cassettes.DEFAULT_MODEL)
            self.assertEqual([call.args[0] for call in upstream.call_args_list], upstreams)

    def test_reject_private_response(self):
        tape = Tape(self.path, record=True)
        tape.capture(REQ, b'{"content":"/home/example"}', "application/json")
        with self.assertRaisesRegex(ValueError, "unsafe"):
            tape.finish()
        self.assertFalse(self.path.exists())


if __name__ == "__main__":
    unittest.main()
