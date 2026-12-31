import asyncio
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import Mock, patch
from urllib.request import urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.append(str(Path(__file__).resolve().parents[3] / "bridge/tests"))
import skybench_release as sky
from fake_app import FakeApp, TOKEN, until


class SkyBenchConnection(unittest.IsolatedAsyncioTestCase):
    async def test_saved_draft_over_http_and_app_socket(self) -> None:
        trial = sky.driver.task("job-application-2")
        addresses: list[str] = []

        @contextmanager
        def browser(url: str) -> Iterator[None]:
            with urlopen(url + "state", timeout=3) as reply:
                self.assertFalse(json.load(reply)["started"])
            addresses.append(url)
            yield

        with tempfile.TemporaryDirectory() as folder:
            async with FakeApp() as app:
                link = Path(folder) / "mcp.json"
                link.write_text(json.dumps({"port": app.port, "token": TOKEN}))
                playing = asyncio.create_task(asyncio.to_thread(sky.native.play, trial, link, browser))
                await until(lambda: app.busy)
                self.assertEqual(app.received[0]["text"], trial.info["prompt"])
                with urlopen(addresses[0], json.dumps({"answer": trial.expected}).encode(), timeout=3) as reply:
                    self.assertEqual(reply.status, 200)
                result = await asyncio.wait_for(playing, 5)
                self.assertTrue(trial.grade(result)["passed"])
                self.assertFalse(app.busy)

    async def test_a_question_or_failure_ends_the_form_and_is_named(self) -> None:
        @contextmanager
        def browser(url: str) -> Iterator[None]:
            urlopen(url + "state", timeout=3).close()
            yield

        for event, outcome in (({"kind": "confirm", "question": "Click \u201cPay\u201d?\n::error::##[error]"}, "AskedUser"),
                               ({"kind": "failed", "reason": "Too many \u201csteps\u201d\n::error::"}, "RuntimeError")):
            console = io.StringIO()
            with self.subTest(outcome=outcome), tempfile.TemporaryDirectory() as folder, redirect_stdout(console):
                async with FakeApp() as app:
                    link = Path(folder) / "mcp.json"
                    link.write_text(json.dumps({"port": app.port, "token": TOKEN}))
                    with patch.object(sky, "process"), patch.object(sky.native, "endpoint", return_value=link), \
                            patch.object(sky.native, "safari", browser), patch.object(sky, "chromium", browser):
                        trying = asyncio.create_task(asyncio.to_thread(
                            sky.attempt, "job-application-2", "app", "stand-in", Path(folder)))
                        await until(lambda: app.busy)
                        await app.emit(**event)
                        result = await asyncio.wait_for(trying, 10)
                    self.assertEqual((result.outcome, result.correct), (outcome, None))
                    self.assertIn("stop", [message["type"] for message in app.received])
            said = event.get("question") or event["reason"]
            self.assertEqual(console.getvalue(), f"job-application-2 ended early: {ascii(said).replace('##[', '## [')}\n")


class Release(unittest.TestCase):
    def setUp(self) -> None:
        self.console = self.enterContext(redirect_stdout(io.StringIO()))
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.summary = self.home / "summary"
        self.results = self.home / "results.jsonl"

    def test_usage_from_local_provider(self) -> None:
        received = []

        class Provider(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"  # the relay reuses the connection for the second call

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append((self.path, self.headers["Authorization"], body["model"]))
                reply = json.dumps({"model": body["model"], "choices": [{"message": {"content": "ok"}}],
                                    "usage": {"prompt_tokens": 2, "completion_tokens": 1, "cost": .006}}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(reply)))
                self.end_headers()
                self.wfile.write(reply)

        def play(trial: sky.driver.Task, app: str, home: Path, gateway: str) -> dict:
            request = json.dumps({"model": sky.DEFAULT_MODEL, "messages": []}).encode()
            for _ in range(2):
                with urlopen(gateway + "/chat/completions", request, timeout=3) as reply:
                    self.assertEqual(reply.status, 200)
            return dict(answer=trial.expected, seconds=17)

        with HTTPServer(("127.0.0.1", 0), Provider) as provider, patch.object(sky, "play", side_effect=play), \
                patch.object(sky, "OPENROUTER", f"http://127.0.0.1:{provider.server_port}/api/v1"):
            provider.timeout = 3
            thread = threading.Thread(target=provider.handle_request, daemon=True)
            thread.start()
            result = sky.attempt("job-application-2", "app", "stand-in", self.home)
            thread.join(4)
        self.assertEqual(received, [("/api/v1/chat/completions", "Bearer stand-in", sky.DEFAULT_MODEL)] * 2)
        self.assertEqual((result.calls, result.usd, result.outcome), (2, .012, "pass"))

    def test_refuses_local_or_unfunded_launch(self) -> None:
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(SystemExit, "hosted"):
            sky.main()
        with patch.dict(os.environ, {"RUNNER_ENVIRONMENT": "github-hosted", "OPENROUTER_API_KEY": ""}), \
                patch.object(sys, "stdin", io.StringIO("")), self.assertRaisesRegex(SystemExit, "key"):
            sky.main()

    def test_real_grader_and_partial_report(self) -> None:
        def play(trial: sky.driver.Task, link: Path, browser: object) -> dict:
            self.assertTrue(link.is_file())
            self.assertFalse("OPENROUTER_API_KEY" in os.environ)
            if self.results.exists():
                self.assertIn("job-application-2", self.summary.read_text())
                if "job-application-4" in self.results.read_text():
                    raise TimeoutError("private diagnostic")
                return dict(answer=dict(trial.expected, years_full_time="wrong"), seconds=18)
            return dict(answer=trial.expected, seconds=17)

        def start(command: list[str], **options: dict) -> Mock:
            env = options["env"]
            self.assertEqual(command, ["installed-app"])
            self.assertEqual(env["OPENROUTER_API_KEY"], "nullius-relay")
            self.assertTrue(env["OPENSKYDIVE_GATEWAY_URL"].startswith("http://127.0.0.1:"))
            link = Path(env["OPENSKYDIVE_MCP_FILE"])
            link.touch()
            if launch.call_count > 1:  # the first app ends before it writes a run log
                (link.parent / "runs").mkdir()
                (link.parent / "runs/task.jsonl").write_text(f"run {launch.call_count}")
            return Mock(**{"poll.return_value": None})

        calls = [{"cost_usd": .01, "status": 200}, {"cost_usd": .02, "status": 200}]
        with patch.dict(os.environ, {"RUNNER_ENVIRONMENT": "github-hosted", "OPENROUTER_API_KEY": "inherited",
                                     "GITHUB_STEP_SUMMARY": str(self.summary)}), \
                patch.object(sys, "stdin", io.StringIO("stand-in")), \
                patch.object(sys, "argv", ["skybench_release.py", "installed-app", str(self.results)]), \
                patch.object(sky.native, "play", side_effect=play), \
                patch.object(sky.subprocess, "Popen", side_effect=start) as launch, \
                patch.object(sky.relay.Relay, "calls", return_value=calls):
            self.assertEqual(sky.main(), 1)
        self.assertEqual(launch.call_count, 3)
        self.assertIn("Starting job-application-4", self.console.getvalue())
        rows = [json.loads(line) for line in self.results.read_text().splitlines()]
        self.assertEqual([row["unit"] for row in rows], ["job-application-2", "job-application-4", "job-application-5"])
        self.assertEqual([row["outcome"] for row in rows], ["pass", "miss", "TimeoutError"])
        self.assertEqual([row["correct"] for row in rows], [15, 14, None])
        self.assertEqual([row["seconds"] for row in rows], [17, 18, None])
        self.assertEqual(rows[0]["fields"], 15)
        self.assertEqual(rows[0]["usd"], .03)
        self.assertEqual(rows[0]["calls"], 2)
        self.assertNotIn("private diagnostic", self.results.read_text() + self.summary.read_text())
        self.assertEqual({log.name: log.read_text() for log in (self.home / "skybench-runs").iterdir()},
                         {"job-application-4-task.jsonl": "run 2", "job-application-5-task.jsonl": "run 3"})

    def test_run_log_survives_an_unexpected_error(self) -> None:
        def crash(unit: str, app: str, key: str, home: Path) -> None:
            (home / "runs").mkdir()
            (home / "runs/task.jsonl").write_text("paused")
            raise ValueError("unexpected")

        with patch.dict(os.environ, {"RUNNER_ENVIRONMENT": "github-hosted", "GITHUB_STEP_SUMMARY": str(self.summary)}), \
                patch.object(sys, "stdin", io.StringIO("stand-in")), \
                patch.object(sys, "argv", ["tool", "app", str(self.results)]), \
                patch.object(sky, "attempt", side_effect=crash), self.assertRaisesRegex(ValueError, "unexpected"):
            sky.main()
        self.assertEqual((self.home / "skybench-runs/job-application-2-task.jsonl").read_text(), "paused")

    def test_unsaved_run_log_is_reported_without_an_error(self) -> None:
        (self.home / "runs").mkdir()
        (self.home / "runs/task.jsonl").touch()
        with patch.object(sky.shutil, "copyfile", side_effect=PermissionError("private path")):
            sky.keep_run_logs(self.home, "job-application-4", self.home / "saved")
        self.assertEqual(self.console.getvalue(), "Run log of job-application-4 not saved: PermissionError\n")

    def test_all_pass_and_browser_selection(self) -> None:
        for system, name in (("darwin", "Safari"), ("linux", "Google Chrome"), ("win32", "Microsoft Edge")):
            with self.subTest(system=system), patch.object(sys, "platform", system), \
                    patch.object(sky.demo_platform, "browser", return_value=("binary", name)), \
                    patch.dict(os.environ, {"RUNNER_ENVIRONMENT": "github-hosted",
                                            "GITHUB_STEP_SUMMARY": str(self.home / system)}), \
                    patch.object(sys, "stdin", io.StringIO("stand-in")), \
                    patch.object(sys, "argv", ["tool", "app", str(self.results)]), \
                    patch.object(sky.native, "endpoint", return_value=self.home), \
                    patch.object(sky.native, "play", side_effect=self.correct) as run, \
                    patch.object(sky, "process"), patch.object(sky.relay, "Relay") as relay:
                relay.return_value.start.return_value.calls.return_value = [{"status": 200}]
                self.assertEqual(sky.main(), 0)
                self.assertEqual(relay.call_args.args[1], "stand-in")
                self.assertIs(run.call_args.args[2], sky.native.safari if system == "darwin" else sky.chromium)
                summary = (self.home / system).read_text()
                self.assertIn(name, summary)
                self.assertIn("unknown", summary)

    @staticmethod
    def correct(trial: sky.driver.Task, link: Path, browser: object) -> dict:
        return dict(answer=trial.expected, seconds=17)

    def test_invalid_calls_never_score(self) -> None:
        for calls, reason in (([], "NoModelCalls"), ([{"status": 429}], "RateLimitError"),
                              ([{"status": 400, "error": "prompt is too long"}], "ContextWindowExceededError")):
            with patch.object(sky.native, "play", side_effect=self.correct), patch.object(sky, "process"), \
                    patch.object(sky.native, "endpoint"), patch.object(sky.relay, "Relay") as relay:
                proxy = relay.return_value.start.return_value
                proxy.calls.return_value = calls
                result = sky.attempt("job-application-2", "app", "stand-in", self.home)
                self.assertEqual(result.outcome, reason)
                self.assertIsNone(result.correct)
                self.assertIsNone(result.usd)
                proxy.stop.assert_called_once()

    def test_missing_browser(self) -> None:
        with patch.object(sky.demo_platform, "browser", return_value=("", "")), self.assertRaises(FileNotFoundError):
            with sky.chromium("http://127.0.0.1/"):
                self.fail("Opened a missing browser")

    def test_chromium_cleanup_after_failure(self) -> None:
        for path in ("msedge.exe", "/usr/bin/google-chrome"):
            with patch.object(sky.demo_platform, "browser", return_value=(path, "browser")), \
                    patch.object(sky.subprocess, "Popen") as start:
                browser = start.return_value
                browser.wait.side_effect = [subprocess.TimeoutExpired(path, 10), 0]
                with self.assertRaisesRegex(ValueError, "test"):
                    with sky.chromium("http://127.0.0.1/example"):
                        raise ValueError("test")
                command = start.call_args.args[0]
                self.assertEqual(command[0], path)
                self.assertIn("--app=http://127.0.0.1/example", command)
                self.assertTrue(any(flag.startswith("--user-data-dir=") for flag in command))
                browser.terminate.assert_called_once()
                browser.kill.assert_called_once()
                self.assertEqual(browser.wait.call_count, 2)


if __name__ == "__main__":
    unittest.main()
