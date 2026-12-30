"""Offline checks of the Background test's runner (no window, no input, no cloud), with the bridge's python, which has the
driver's package: bridge/.venv/bin/python qa/live/background_run_selftest.py"""
import argparse
import io
import json
import queue
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import background
import background_voice
from background import Front, Outcome, TargetPage, Verdict, Watch


class FakeBridge:
    def __init__(self, *events: dict):
        self.q: queue.Queue = queue.Queue()
        self.sent: list[dict] = []
        for event in events:
            self.q.put((0.0, json.dumps(event)))

    def send(self, message: dict) -> None:
        self.sent.append(message)


class Runner(unittest.TestCase):
    def test_mac_script_uses_the_number_of_the_name_field_in_the_last_read(self):
        def reply(tree):
            return background.type_name("Google Chrome", {"messages": [{"role": "tool", "content": tree}]})
        name = '13 text Name | 44 text field (text-input, collapsed) Name, Placeholder: Your name, Value: ""'
        password = '17 secure text field Password, Protected: true'
        step = reply(name + " | " + password)
        args = json.loads(step["tool_calls"][0]["function"]["arguments"])
        self.assertEqual(args["code"], 'computer.app("Google Chrome").element(44).type_text("Ada")')
        for bad in (password, name + ", Protected: true", name + " | 77 text field Name", "12 text field Nameplate"):
            self.assertNotIn("tool_calls", reply(bad))

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name)

    def through(self, *events: dict) -> tuple[Outcome, list[dict]]:
        bridge = FakeBridge(*events)
        outcome = background.by_bridge(bridge, {"type": "start", "task": "t"}, 0.2, self.out / "events.jsonl")
        self.assertEqual(bridge.sent[0], {"type": "start", "task": "t"})
        return outcome, bridge.sent[1:]

    def test_a_takeover_is_skipped_and_counted_and_a_risky_step_allowed(self):
        outcome, answers = self.through({"type": "confirm", "id": "a", "allow": "Take over"},
                                        {"type": "confirm", "id": "b", "allow": "Submit"}, {"type": "done"})
        self.assertEqual(outcome, Outcome("done", 1))
        self.assertEqual([(a["type"], a["task"], a["id"], a["allow"]) for a in answers],
                         [("answer", "t", "a", False), ("answer", "t", "b", True)])

    def test_each_way_a_task_ends_is_told_apart(self):
        self.assertEqual(self.through({"type": "failed", "reason": "no key"})[0], Outcome("failed: no key"))
        self.assertEqual(self.through({"type": "paused", "reason": "you typed"})[0], Outcome("a pause", 0, "you typed"))
        self.assertEqual(self.through({"type": "paused"})[0], Outcome("a pause", 0, "no reason given"))
        self.assertEqual(self.through({"type": "thinking"})[0], Outcome("timeout"))

    def test_the_log_keeps_an_event_as_said_without_its_picture(self):
        self.through({"type": "confirm", "id": "a", "allow": "发送", "preview": "data:"}, {"type": "done"})
        lines = (self.out / "events.jsonl").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines, ['{"type": "confirm", "id": "a", "allow": "发送"}', '{"type": "done"}'])

    def converse(self, *events: dict) -> tuple[tuple[str, int, str | None], list[dict]]:
        waiting, sent = [(1.0, event) for event in events], []
        bridge = SimpleNamespace(take=lambda seconds: waiting.pop(0) if waiting else None, send=sent.append)
        return background_voice.converse(bridge, "t", 0.2, self.out / "voice.jsonl"), sent

    def test_a_sentence_starts_one_background_task_and_a_change_goes_to_that_task(self):
        said, sent = self.converse({"type": "voice_request", "submit": True, "text": " Type "},
                                   {"type": "voice_audio"},
                                   {"type": "voice_steer", "task": "t", "text": "Type Ada"}, {"type": "done"},
                                   {"type": "voice_request", "submit": True, "text": "never read"})
        self.assertEqual(said, ("done", 0, None))
        ui = {"ui": ["confirm_picture"]}
        self.assertEqual(sent, [
            {"type": "start", "mode": "act", "background": True, "task": "t", "text": "Type", **ui},
            {"type": "follow_up", "task": "t", "text": "Type Ada", "steer": True, **ui}])
        self.assertNotIn("voice_audio", (self.out / "voice.jsonl").read_text(encoding="utf-8"))

    def test_by_voice_too_a_takeover_is_skipped_and_a_risky_step_allowed(self):
        said, sent = self.converse({"type": "confirm", "id": "a", "allow": "Take over"},
                                   {"type": "confirm", "id": "b", "allow": "Submit"}, {"type": "failed", "reason": "gone"})
        self.assertEqual(said, ("failed: gone", 1, None))
        self.assertEqual([(answer["id"], answer["allow"]) for answer in sent], [("a", False), ("b", True)])

    def test_a_pause_by_the_voice_itself_is_no_pause_and_no_task_is_told_from_a_slow_one(self):
        start = {"type": "voice_request", "submit": True, "text": "Type"}
        self.assertEqual(self.converse({"type": "paused", "reason": "Paused by voice"})[0],
                         ("no task: the voice started none", 0, None))
        self.assertEqual(self.converse(start)[0], ("timeout", 0, None))
        self.assertEqual(self.converse({"type": "paused", "reason": "you typed"})[0], ("a pause", 0, "you typed"))
        self.assertEqual(self.converse({**start, "submit": False})[1], [])

    def test_the_front_window_counts_a_loss_only_of_a_focus_it_had(self):
        said = [{"pid": 7}, {"focus": False}, {"focus": True}, {"focus": True}, {"focus": False}, {"focus": False},
                {"pointer": [1, 2]}, {"pointer": [1, 3]}, {"text": "ab"}]
        front = Front(SimpleNamespace(stdout=[json.dumps(line) for line in said]))
        front.listen()
        self.assertEqual((front.pid, front.focus_losses, front.focused, front.pointer_moves, front.text), (7, 1, False, 2, "ab"))

    def test_the_page_keeps_its_geometry_out_of_the_form(self):
        page = TargetPage()
        self.addCleanup(page.server.server_close)
        page.apply({"op": "geometry", "value": {"x": 1}})
        page.apply({"op": "name", "value": "Ada"})
        self.assertEqual((page.geometry, page.state), ({"x": 1}, {"name": "Ada"}))
        self.assertTrue(page.document().endswith(background.GEOMETRY))

    def test_a_browser_that_does_not_load_the_page_is_started_once_more(self):
        def starts(*found: tuple | None) -> tuple[list[str], str]:
            browsers, profiles, said = [], [], io.StringIO()

            def start(command, **_):
                if "background_front.py" in command[1]:
                    raise RuntimeError("the front window is next")
                self.assertTrue(all(browser.wait.called for browser in browsers))
                profiles.append(Path(command[1]).name)
                browsers.append(mock.MagicMock())
                return browsers[-1]

            with (redirect_stdout(said), mock.patch.object(background.subprocess, "Popen", side_effect=start),
                  mock.patch.object(background, "find_target", side_effect=found),
                  mock.patch.object(background, "wait_for", return_value=True),
                  self.assertRaises(RuntimeError) as ended, background.desk("task", "browser", lambda: None)):
                pass
            self.assertEqual(said.getvalue().count("did not load"), found.count(None))
            return profiles, str(ended.exception)

        place = ("App", (1, 2))
        self.assertEqual(starts(None, place), (["1", "2"], "the front window is next"))
        self.assertEqual(starts(None, None), (["1", "2"], "the browser did not load the page twice"))

    def test_a_page_that_did_not_load_is_told_from_a_window_the_driver_does_not_list(self):
        page = TargetPage()
        self.addCleanup(page.server.server_close)
        with (mock.patch.object(background, "Computer", mock.MagicMock()),
              mock.patch.object(background, "wait_for", lambda what, _: bool(what()))):
            self.assertIsNone(background.find_target(page))
            page.apply({"op": "geometry", "value": {"x": 1}})
            with self.assertRaisesRegex(RuntimeError, "the driver lists no app"):
                background.find_target(page)

    def test_nothing_is_typed_once_another_app_is_in_front(self):
        fronts, typed = iter([1, 1, 2]), []
        watch = Watch(lambda: next(fronts), 1, True)
        driver = mock.MagicMock()
        driver.return_value.__enter__.return_value.type_text = typed.append
        with mock.patch.object(background, "Computer", driver), mock.patch.object(background.sys, "platform", "darwin"):
            worker = threading.Thread(target=watch.type, daemon=True)
            worker.start()
            worker.join(5)
        self.assertEqual((watch.typed, typed, worker.is_alive()), ("abc", ["b", "c"], False))

    def test_the_drivers_answers_are_read_from_the_last_request(self):
        messages = [{"role": "user", "content": "x"}, {"role": "tool", "content": "one"},
                    {"role": "tool", "content": [{"type": "text", "text": "two"}, {"type": "image"}]}]
        self.assertEqual(background.step_replies([{"messages": []}, {"messages": messages}]), ["one", "two\n"])
        self.assertEqual(background.step_replies([]), [])

    def test_a_step_the_driver_refuses_ends_the_driver_case_and_is_named(self):
        place = SimpleNamespace(app="App", star=(1, 2))
        driver = mock.MagicMock()
        with mock.patch.object(background, "Computer", driver):
            self.assertEqual(background.by_driver(place), Outcome("done"))
            app = driver.return_value.__enter__.return_value.app.return_value
            app.element.return_value.click.side_effect = ValueError("gone")
            self.assertEqual(background.by_driver(place), Outcome("Pick Banana: ValueError: gone"))

    def test_one_run_that_does_not_pass_fails_the_suite_and_act_is_skipped_where_it_shows_nothing(self):
        def exit_code(system: str, cases: tuple[str, ...], *verdicts: Verdict) -> tuple[int, list[tuple[str, int]], str]:
            args, said = argparse.Namespace(cases=cases, runs=2), io.StringIO()
            with (mock.patch.object(background, "options", lambda: args), redirect_stdout(said),
                  mock.patch.object(background.sys, "platform", system),
                  mock.patch.object(background, "judged", side_effect=verdicts) as judged):
                code = background.main()
            return code, [(call.args[0], call.args[2]) for call in judged.call_args_list], said.getvalue()

        ok, bad = Verdict.PASS, Verdict.FAIL
        self.assertEqual(exit_code("darwin", ("driver", "act"), ok, ok, ok), (0, [("driver", 0), ("act", 0), ("act", 1)], ""))
        self.assertEqual(exit_code("darwin", ("task",), ok, bad)[0], 1)
        code, ran, said = exit_code("linux", ("task", "act"), ok, ok)
        self.assertEqual((code, ran), (0, [("task", 0), ("task", 1)]))
        self.assertIn("SKIP act", said)
        self.assertEqual(exit_code("linux", ("act",))[0], 1)



class FrontApp(unittest.TestCase):
    def test_a_window_manager_that_starts_late_is_waited_for(self) -> None:
        with mock.patch.object(background, "front_reader", side_effect=[None, None, int]), mock.patch.object(background.time, "sleep"):
            self.assertIs(background.front_app_reader(), int)

    def test_without_a_window_manager_the_test_ends(self) -> None:
        with (mock.patch.object(background, "front_reader", return_value=None), mock.patch.object(background.time, "sleep"),
              self.assertRaisesRegex(SystemExit, "window manager is needed")):
            background.front_app_reader()

if __name__ == "__main__":
    unittest.main()
