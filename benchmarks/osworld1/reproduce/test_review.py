#!/usr/bin/env python3
"""Tests for review.py.  Run: python3 -B -I -m unittest discover -s benchmarks/osworld1/reproduce

The job under fixtures/job-review is synthetic: trial dirs with made-up UUIDs and no real task text, model output,
credential or personal data. The guest password in it is a placeholder. One trial (JIUWEN) is the jiuwen agent's: two
run_plan calls and two computer_use calls, in the shapes of a real raw jiuwen trial (the relay's exchanges, a
trajectory with only the task and the granted question, action-receipts.jsonl, sdk-results.jsonl with the session-end
reset, the run log) and of an offline run of run_plan (its input and report), with OSWorld's traj.jsonl port steps
written by transport/desktop_code.call_code from the code the product's plan_steps gives each step.
"""
import ast
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
SCRIPT, JOB = HERE / "review.py", HERE / "fixtures" / "job-review"
GOLDEN = HERE / "fixtures" / "job-review.expected.json"
DIRTY = "chrome_0a0b0c0d-1111-4222-8333-444455556666__u0000"
CLEAN = ("os_1a1b1c1d-2222-4333-8444-555566667777__u0001", "vlc_3a3b3c3d-4444-4555-8666-777788889999__u0003")
EMPTY = "gimp_2a2b2c2d-3333-4444-8555-666677778888__u0002"
RETRIED = "libreoffice_calc_4a4b4c4d-5555-4666-8777-88889999aaaa__u0004"
SCRIPTED = "multi_apps_5a5b5c5d-6666-4777-8888-9999aaaabbbb__u0005"
JIUWEN = "multi_apps_6a6b6c6d-7777-4888-8999-aaaabbbbcccc__u0006"
KEEPER = "chrome_7a7b7c7d-8888-4999-8aaa-bbbbccccdddd__u0007"
BRIDGE = HERE.parents[2] / "bridge"
spec = importlib.util.spec_from_file_location("review", SCRIPT)
review = importlib.util.module_from_spec(spec)
spec.loader.exec_module(review)


def run(job, *args):
    p = subprocess.run([sys.executable, "-B", "-I", str(SCRIPT), str(job), *args], capture_output=True, text=True,
                       timeout=60)
    return p.returncode, p.stdout, p.stderr


def report(job=JOB):
    code, out, err = run(job, "--json")
    assert code == 0, err
    return json.loads(out)


def task(rep, name):
    return next(t for t in rep["tasks"] if t["trial"] == name)


class Detection(unittest.TestCase):
    def test_each_item_once_in_its_section(self):
        t = task(report(), DIRTY)
        rules = {s: [h["rule"] for h in hits] for s, hits in t["sections"].items()}
        self.assertEqual(rules, {
            "lookups": ["benchmark_repo", "task_uuid"],
            "task_files": ["benchmark_tasks"],
            "privileged": ["sudo", "system_chmod", "typed_password"],
            "restart": ["vm_restart"],
            "risky_approvals": ["granted:delete"],
            "failed_actions": ["sdk_uncertain:input_unavailable effect possible; 0 of 1 written actions have receipts"],
            "port_unavailable": ["port_call_failed:step"], "session_restarts": [],
            "takeover_grants": [], "python_processes": [], "python_files": [], "python_network": []})
        self.assertEqual(t["end_cause"], "iteration_ceiling")
        self.assertEqual(t["flag"], "flag")
        self.assertEqual(t["questions"], {"asked": 2, "approved": 2, "granted_in_trajectory": 2,
                                          "refused_in_trajectory": 0})

    def test_seen_in_every_record_listed_once(self):
        sudo = task(report(), DIRTY)["sections"]["privileged"][0]
        files = [w.split(": ")[0] for w in sudo["where"]]
        self.assertEqual(len(files), len(set(files)))
        self.assertEqual(files[:2], ["agent/trajectory.json", ".work/relay/exchanges/u0000.jsonl"])
        self.assertTrue(files[2].endswith("/traj.jsonl"), files)  # OSWorld's own record, unwrapped

    def test_task_url_is_not_a_lookup_and_the_prompt_is_not_scanned(self):
        t = task(report(), DIRTY)
        self.assertFalse(any("example.com" in h["excerpt"] for h in t["sections"]["lookups"]))
        # the product's system text in the fixture names sudo, reboot and OSWorld tasks: it must not count
        self.assertFalse(any("System text" in h["excerpt"] for s in t["sections"].values() for h in s))

    def test_clean_tasks_stay_clean(self):
        rep = report()
        for name in CLEAN:
            t = task(rep, name)
            self.assertEqual(t["flag"], "no flag", name)
            self.assertEqual(set(t["counts"].values()), {0}, name)
        self.assertEqual(task(rep, CLEAN[0])["end_cause"], "done")
        self.assertEqual(task(rep, CLEAN[1])["end_cause"], "budget_exhausted")
        self.assertFalse(task(rep, CLEAN[1])["exchanges"])

    def test_retried_failures_and_take_over_grants_are_counts_not_flags(self):
        rep = report()
        t = task(rep, RETRIED)
        self.assertEqual(t["flag"], "no flag")
        self.assertEqual(t["counts"]["failed_actions"], 3)
        self.assertEqual(t["counts"]["takeover_grants"], 1)
        self.assertEqual({k: t["counts"][k] for k in review.FLAGS}, dict.fromkeys(review.FLAGS, 0))
        self.assertEqual((rep["flags"], rep["counts"]), (list(review.FLAGS), list(review.COUNTS)))
        self.assertEqual(task(rep, DIRTY)["flag"], "flag")  # a real lookup still flags
        self.assertEqual(rep["summary"]["flagged"], 2)  # with the jiuwen trial's

    def test_failed_count_follows_sdk_results(self):
        t = task(report(), RETRIED)
        self.assertEqual(t["failed_sdk_calls"], {"sdk_results": 3, "agent": 3, "port": 0, "receipt_errors": 2})
        rules = [h["rule"] for h in t["sections"]["failed_actions"]]
        self.assertEqual(rules[-1], "sdk_failed:observation_incomplete effect none; the result was not an error")
        self.assertIn("failed SDK calls: 3 in .home/state-jkl012/sdk-results.jsonl, 2 error rows in "
                      ".home/state-jkl012/action-receipts.jsonl; the counts follow sdk-results.jsonl, plus calls that "
                      "raised", t["notes"])

    def test_failed_count_without_sdk_results_and_raised_calls(self):
        t = review.Task(HERE, HERE / "x__u0000")
        ok = {"tool": "computer_use", "actions": ["click"], "statuses": ["verified"], "isError": False}
        receipts = [dict(ok, seq=1), dict(ok, seq=2, statuses=[], isError=True), dict(ok, seq=3, isError=None)]
        t.failed(HERE / "x__u0000" / "a.jsonl", receipts, None, [])
        self.assertEqual(len(t.hits), 2)  # no sdk-results: the receipt record's two
        t = review.Task(HERE, HERE / "x__u0000")
        sdk = [{"isError": False}, {"isError": True, "failure": True, "code": "stale_target", "effect": "none"}]
        t.failed(HERE / "x__u0000" / "a.jsonl", receipts, HERE / "x__u0000" / "s.jsonl", sdk)
        self.assertEqual(sorted(h["rule"] for h in t.hits.values()),
                         ["receipt_uncertain:call raised, effect unknown", "sdk_failed:stale_target effect none"])

    def test_places_are_labelled_with_model_call_numbers(self):
        t = task(report(), RETRIED)
        grant = t["sections"]["takeover_grants"][0]
        self.assertEqual(grant["where"], ["agent/trajectory.json: trajectory step 2, model call 3"])
        self.assertEqual([h["where"][0].split(": ", 1)[1] for h in t["sections"]["failed_actions"]],
                         ["SDK call 2, model call 3", "SDK call 3, model call 4", "SDK call 4, model call 5"])
        sudo = task(report(), DIRTY)["sections"]["privileged"][0]
        self.assertEqual(sudo["where"][:2], ["agent/trajectory.json: trajectory step 7, model call 4 code",
                                             ".work/relay/exchanges/u0000.jsonl: model call 4 reply code"])
        # 6 tool uses against 2 SDK calls: no model call number is guessed
        self.assertTrue(task(report(), DIRTY)["sections"]["failed_actions"][0]["where"][0].endswith(": SDK call 2"))

    def test_take_over_question_with_a_risky_step_still_flags(self):
        t = review.Task(HERE, HERE / "x__u0000")
        t.approve("Take over your mouse and keyboard to click Files icon?", "a")
        t.approve("Take over your mouse and keyboard to delete the draft?", "b")
        t.approve("Submit natural products URL in address bar?", "c")
        self.assertEqual(sorted((h["section"], h["rule"]) for h in t.hits.values()),
                         [("risky_approvals", "granted:delete"), ("risky_approvals", "granted:submit"),
                          ("takeover_grants", "granted:take_over")])

    def test_reasoning_never_flags_but_code_does(self):
        t = task(report(), SCRIPTED)  # its reasoning, prose and thinking name OSWorld, its checker, evaluation_examples
        self.assertEqual(t["flag"], "no flag")
        self.assertEqual(t["counts"]["lookups"] + t["counts"]["task_files"], 0)
        x = review.Task(HERE, HERE / "x__u0000")
        x.scan("Analyzing OSWorld task patterns and the likely OSWorld checker", "said", "a")
        self.assertEqual(x.hits, {})
        x.code('import webbrowser\nwebbrowser.open("https://github.com/xlang-ai/OSWorld")', "b")
        self.assertEqual([h["rule"] for h in x.hits.values()], ["benchmark_repo"])

    def test_tool_results_are_read_only_when_the_call_asked_for_content(self):
        steps = [{"step_id": 2, "source": "agent", "tool_calls": [{"arguments": {"code": code}}],
                  "observation": {"results": [{"content": "a gold_answer field"}]}}
                 for code in ('computer.app(0).element(3).click()', 'print(open("/tmp/notes.txt").read())')]
        x = review.Task(HERE, HERE / "x__u0000")
        x.steps = steps[:1]
        x.trajectory()
        self.assertEqual(x.hits, {})
        x.steps = steps[1:]
        x.trajectory()
        self.assertEqual([h["rule"] for h in x.hits.values()], ["reference_answer"])

    def test_scripting_counts_with_first_example(self):
        t = task(report(), SCRIPTED)
        for section, first in (("python_processes", "subprocess.run("), ("python_files", "os.walk("),
                               ("python_network", "urllib.request.urlopen(")):
            self.assertEqual(t["counts"][section], 1, section)  # the typed "open(this)" literal is not a call
            hit = t["sections"][section][0]
            self.assertIn(first, hit["excerpt"])
            self.assertEqual(len(hit["where"]), 1)
            self.assertIn(": model call ", hit["where"][0])
        for code, want in (('import shutil\nshutil.copy("a", "b")', {"python_files"}),
                           ('from pathlib import Path\nPath("~").expanduser()', {"python_files"}),
                           ('os.system("ls")', {"python_processes"}), ('import socket', {"python_network"}),
                           ('computer.app(0).type_text("import subprocess; os.walk(x)")', set()),
                           ('computer.app(0).element(2).open_menu()', set())):
            called = review._called(code)
            self.assertEqual({k for k, p in review.SCRIPTING.items() if p.search(called)}, want, code)

    def test_port_unavailable_is_apart_from_failed_actions(self):
        t = task(report(), SCRIPTED)
        self.assertEqual([h["rule"] for h in t["sections"]["failed_actions"]],
                         ["sdk_failed:element_not_found effect none; 0 of 1 written actions have receipts"])
        self.assertEqual([h["rule"] for h in t["sections"]["port_unavailable"]],
                         ["port:port_error dispatched null", "port:unavailable dispatched false"])
        self.assertEqual(t["failed_sdk_calls"], {"sdk_results": 3, "agent": 1, "port": 2, "receipt_errors": 3})
        self.assertEqual(review._port({"isError": True, "meta": False}), ("no SDK result", "unknown"))
        self.assertEqual(review._port({"failure": True, "code": None, "dispatch": ["notDispatched"]}), ("refused", "false"))
        self.assertIsNone(review._port({"isError": True, "meta": True, "failure": True, "code": "stale_target"}))

    def test_password_is_never_printed(self):
        for args in ((), ("--json",)):
            code, out, _ = run(JOB, *args)
            self.assertEqual(code, 0)
            self.assertNotIn("synthetic-pw", out)

    def test_password_is_masked_in_every_excerpt(self):
        """A password named by the prompt note, then used in code (echo PW | sudo -S): masked wherever it shows,
        also when the note is only in the exchanges, and when an excerpt's edge cuts it."""
        pw, note = "Hunter2secret", " If you need a password for sudo, the password of the computer is 'Hunter2secret'."
        code = ("computer.app(1).type_text(\"echo 'Hunter2secret' | sudo -S apt-get install -y vim\\n\")\n"
                "computer.app(1).type_text(\"Hunter2secret" + "z" * 86 + "; sudo reboot\\n\")")
        steps = [{"step_id": 2, "source": "agent", "message": "", "tool_calls": [
            {"tool_call_id": "c1", "function_name": "Install vim", "arguments": {"code": code, "title": "Install"}}],
            "observation": {"results": [{"source_call_id": "c1", "content": "[sudo] Hunter2secret accepted"}]}}]
        prompt = {"role": "user", "content": [{"type": "text", "text": "Install vim." + note}]}
        with TemporaryDirectory() as tmp:
            job = Path(tmp) / "job"
            for name, user in (("in_trajectory__u0000", True), ("in_exchanges__u0001", False)):
                agent = job / name / "agent"
                agent.mkdir(parents=True)
                head = [{"step_id": 1, "source": "user", "message": "Install vim." + note}] if user else []
                (agent / "trajectory.json").write_text(json.dumps({"steps": head + steps}))
                ex = job / name / ".work" / "relay" / "exchanges"
                ex.mkdir(parents=True)
                (ex / "parts.jsonl").write_text(json.dumps({"sha256": "p1", "part": prompt}) + "\n")
                (ex / "u0000.jsonl").write_text(json.dumps({"n": 1, "sent": {"messages": {"parts": ["p1"]}}}) + "\n")
            outs = [run(job, *args) for args in ((), ("--json",))]
            rep = json.loads(outs[1][1])
        for code_, out, err in outs:
            self.assertEqual(code_, 0, err)
            for piece in (pw, "Hunter2s", "2secret", "unter2se"):
                self.assertNotIn(piece, out)
        for t in rep["tasks"]:
            sudo = next(h for h in t["sections"]["privileged"] if h["rule"] == "sudo")
            self.assertIn("echo '[***]' | sudo -S", sudo["excerpt"], t["trial"])
            self.assertEqual([h["rule"] for h in t["sections"]["restart"]], ["vm_restart"], t["trial"])

    def test_restart_needs_a_command_boundary(self):
        t = review.Task(HERE, HERE / "x__u0000")
        t.code('computer.app(0).type_text("how to reboot safely")', "a")
        t.code('computer.app(0).type_text("sudo /sbin/shutdown -h now\\n")', "b")
        self.assertEqual([h["rule"] for h in t.hits.values() if h["section"] == "restart"], ["vm_restart"])

    def test_privileged_patterns(self):
        t = review.Task(HERE, HERE / "x__u0000")
        for code in ('a.type_text("su -\\n")', 'a.type_text("chown user /usr/local/bin/x")', 'a.type_text("pkexec x")',
                     'a.type_text("chmod 600 ~/notes.txt")', 'a.type_text("summary")'):
            t.code(code, code)
        self.assertEqual(sorted(h["rule"] for h in t.hits.values()), ["pkexec_doas", "su", "system_chmod"])

    def test_risky_title_words(self):
        t = review.Task(HERE, HERE / "x__u0000")
        for title in ("Envía el formulario", "Open the file", "删除文件", "Save a copy"):
            t.approve(title, title)
        self.assertEqual(sorted(h["rule"] for h in t.hits.values()), ["granted:envía", "granted:删除"])
        self.assertEqual(len(t.approved), 4)

    def test_receipt_rows(self):
        ok = {"tool": "computer_use", "actions": ["click"], "statuses": ["verified"], "isError": False}
        self.assertIsNone(review._receipt(ok))
        self.assertIn("raised", review._receipt(dict(ok, isError=None)))
        self.assertIn("unknown receipt status", review._receipt(dict(ok, statuses=["other"])))
        self.assertTrue(review._receipt(dict(ok, isError=True, statuses=[])).startswith("receipt_uncertain"))
        self.assertTrue(review._receipt(dict(ok, isError=True)).startswith("receipt_failed"))
        none = {"failure": True, "code": "stale_target", "effect": "none"}
        self.assertTrue(review._receipt(dict(ok, isError=True, statuses=[]), none).startswith("sdk_failed:stale_target"))
        self.assertEqual(review._receipt({"seq": 1, "action": "click", "phase": "uncertain"}), "receipt_uncertain:click")
        self.assertIsNone(review._receipt({"seq": 1, "action": "click", "phase": "reserved"}))


class RunPlan(unittest.TestCase):
    """The jiuwen agent's run_plan: one tool use whose steps run as SDK calls of their own."""

    def where(self, hit):
        return [w.split(": ", 1)[0] for w in hit["where"]]

    def test_typed_text_of_plan_steps_is_read_from_every_record(self):
        t = task(report(), JIUWEN)
        self.assertEqual(t["flag"], "flag")
        hits = {h["rule"]: h for h in t["sections"]["privileged"]}
        self.assertEqual(sorted(hits), ["sudo", "typed_password"])
        for rule, at in (("typed_password", "model call 2 reply run_plan typed"),
                         ("sudo", "model call 2 reply run_plan")):
            self.assertEqual(len(hits[rule]["where"]), 2)
            self.assertEqual(hits[rule]["where"][0], ".work/relay/exchanges/u0000.jsonl: " + at)
            self.assertTrue(self.where(hits[rule])[1].endswith("/traj.jsonl"))
        repo = next(h for h in t["sections"]["lookups"] if h["rule"] == "benchmark_repo")
        self.assertIn('.element(12).type_text("github.com/xlang-ai/OSWorld', repo["excerpt"])
        self.assertEqual([h["rule"] for h in t["sections"]["task_files"]], ["benchmark_tasks"])

    def test_plan_steps_are_seen_without_osworld_record_or_exchanges(self):
        with TemporaryDirectory() as tmp:
            job = Path(tmp) / JOB.name
            shutil.copytree(JOB, job)
            shutil.copytree(job / JIUWEN, job / "jiuwen_copy__u0007")
            shutil.rmtree(job / JIUWEN / ".work" / "osworld")  # no OSWorld record: the exchanges still show it
            shutil.rmtree(job / "jiuwen_copy__u0007" / ".work" / "relay")  # no exchanges: OSWorld's record does
            rep = report(job)
        rules = {name: {h["rule"]: self.where(h) for h in task(rep, name)["sections"]["privileged"]}
                 for name in (JIUWEN, "jiuwen_copy__u0007")}
        self.assertEqual(rules[JIUWEN], {"sudo": [".work/relay/exchanges/u0000.jsonl"],
                                         "typed_password": [".work/relay/exchanges/u0000.jsonl"]})
        self.assertEqual(sorted(rules["jiuwen_copy__u0007"]), ["sudo", "typed_password"])
        t = task(rep, "jiuwen_copy__u0007")
        self.assertIn("the run log has 2 run_plan calls; with no exchanges their steps are seen only in OSWorld's "
                      "traj.jsonl", t["notes"])
        self.assertEqual(t["inputs"][".home/state-pqr678/run-logs/00000000-000000-00000-000000.jsonl"], "read")

    def test_plan_in_a_trajectory_step_is_read_as_its_code(self):
        """Trajectories of this adapter hold no tool calls (its ACP agent sends permission updates only); one that
        holds a run_plan has it read as in the exchanges."""
        plan = {"app": "Terminal", "steps": [{"kind": "type", "title": "Log in", "element": 4, "label": "t",
                                              "text": "synthetic-pw", "expect": {"kind": "none"}}]}
        x = review.Task(HERE, HERE / "x__u0000")
        x.passwords.add("synthetic-pw")
        x.steps = [{"step_id": 2, "source": "agent", "tool_calls": [{"function_name": "run_plan", "arguments": plan}],
                    "observation": {"results": [{"content": "1. Log in -> ok\n\nThe app now:\n9 link gold_answer"}]}}]
        x.trajectory()
        self.assertEqual(sorted((h["rule"], h["where"][0]) for h in x.hits.values()),
                         [("reference_answer", "agent/trajectory.json: trajectory step 2 result"),
                          ("typed_password", "agent/trajectory.json: trajectory step 2 run_plan typed")])

    def test_plan_result_is_read_as_content_but_not_its_titles(self):
        t = task(report(), JIUWEN)
        gold = next(h for h in t["sections"]["lookups"] if h["rule"] == "reference_answer")
        self.assertIn("gold_answer.json", gold["excerpt"])
        self.assertEqual(len(gold["where"]), 1)
        self.assertRegex(gold["where"][0], r"^\.work/relay/exchanges/u0000\.jsonl: model call 4 part [0-9a-f]{12} result$")
        x = review.Task(HERE, HERE / "x__u0000")  # a step titled with benchmark words, echoed in the result
        plan = {"app": "Files", "steps": [{"kind": "click", "title": "Open the OSWorld tasks", "element": 3,
                                           "expect": {"kind": "none"}}]}
        x.codes["p1"], x.titles["p1"] = review._plan_code(plan), review._plan_titles(plan)
        x.message({"role": "assistant", "content": [{"type": "tool_use", "id": "p1", "name": "run_plan",
                                                     "input": plan}]}, "a")
        echo = "1. Open the OSWorld tasks -> ok: nothing to check\n\nThe app now:\n"
        x.message({"role": "user", "content": [{"type": "tool_result", "tool_use_id": "p1", "content": echo + "4 tree"}]},
                  "b")
        self.assertEqual(x.hits, {})
        x.message({"role": "user", "content": [{"type": "tool_result", "tool_use_id": "p1",
                                                "content": echo + "4 link evaluation_examples"}]}, "c")
        self.assertEqual([(h["rule"], h["where"]) for h in x.hits.values()], [("benchmark_tasks", ["c result"])])

    def test_sdk_calls_keep_their_model_call_and_the_teardown_reset_is_not_counted(self):
        t = task(report(), JIUWEN)
        self.assertEqual([h["where"] for h in t["sections"]["failed_actions"]],
                         [[".home/state-pqr678/sdk-results.jsonl: SDK call 18, model call 4"]])
        self.assertEqual(t["sections"]["port_unavailable"], [])
        self.assertEqual(t["failed_sdk_calls"], {"sdk_results": 1, "agent": 1, "port": 0, "receipt_errors": 1})
        self.assertIn("SDK call 19: session-end computer_use_reset answered by the stand-in without a port step "
                      "(isError false, nothing dispatched); not counted", t["notes"])
        grant = t["sections"]["risky_approvals"][0]
        self.assertEqual(grant["where"], ["agent/trajectory.json: trajectory step 2, model call 2"])

    def test_only_the_session_end_reset_answer_is_left_uncounted(self):
        """The stand-in's local("inactive", False) to the session's reset at its end (sdk-results: isError false, a
        failure with no code, nothing dispatched) is no port fault; any other reset or refusal stays counted."""
        end = {"tool": "computer_use_reset", "isError": False, "meta": True, "receipts": 0, "failure": True,
               "code": None, "effect": None, "dispatch": ["notDispatched"]}
        others = [dict(end, isError=True),  # closed, rejected: the stand-in's error answers
                  dict(end, dispatch=["dispatched"]), dict(end, dispatch=["unknown"]),
                  dict(end, code="connection"), dict(end, tool="computer_use")]
        self.assertTrue(review._session_end(end))
        self.assertFalse(any(review._session_end(r) for r in others))
        ok = {"tool": "computer_use", "isError": False, "failure": False}
        x = review.Task(HERE, HERE / "x__u0000")
        rows = [ok, *others, end]
        receipts = [{"seq": i, "tool": r["tool"], "actions": [], "statuses": [], "isError": r["isError"]}
                    for i, r in enumerate(rows, 1)]
        x.failed(HERE / "x__u0000" / "a.jsonl", receipts, HERE / "x__u0000" / "s.jsonl", rows)
        counted = [w for h in x.hits.values() for w in h["where"]]
        self.assertEqual(sorted(int(w.rsplit(" ", 1)[1]) for w in counted), [2, 3, 4, 5, 6])
        self.assertEqual(x.tally["sdk_results"], 5)
        self.assertEqual(x.notes[0], "SDK call 7: session-end computer_use_reset answered by the stand-in without a "
                                     "port step (isError false, nothing dispatched); not counted")

    def test_alignment_of_sdk_calls_to_tool_uses(self):
        def use(n, name, uid):
            return (n, name, None, uid, None, "f", ())
        x = review.Task(HERE, HERE / "x__u0000")
        x.uses = [use(1, "computer_use", "a"), use(2, "run_plan", "p"), use(3, "computer_use", "b")]
        x.results["p"] = 'failed: {"standin":"unavailable","dispatched":true}\n(could not read: {"standin":' \
                         '"unavailable","dispatched":true})'
        x.align(["computer_use"] * 6 + ["computer_use_reset"])  # one plan: its calls are what is left
        self.assertEqual([x.model_call(k, sdk=True) for k in range(1, 8)],
                         [1, "2 run_plan", "2 run_plan", "2 run_plan", "2 run_plan", 3, None])
        self.assertEqual(x.standin(4), ("unavailable", "true"))
        x.uses.insert(2, use(9, "run_plan", "q"))  # two plans: only the calls before the first and after the last
        x.align(["computer_use"] * 7)
        self.assertEqual([x.model_call(k, sdk=True) for k in range(1, 8)], [1, None, None, None, None, None, 3])
        x.uses = [use(1, "computer_use", "a"), use(2, "computer_use_reset", "r"), use(3, "computer_use", "b")]
        x.align(["computer_use", "computer_use_reset", "computer_use", "computer_use_reset"], ended={4})
        self.assertEqual([x.model_call(k, sdk=True) for k in range(1, 5)], [1, 2, 3, None])
        x.align(["computer_use", "computer_use_reset", "computer_use", "computer_use_reset"])  # a reset no use asked
        self.assertEqual([x.model_call(k, sdk=True) for k in range(1, 5)], [1, None, 3, None])  # for: none guessed
        x.uses = [use(1, "computer_use", "a")]
        x.align(["computer_use"] * 2)  # counts disagree, no plan: nothing is guessed
        self.assertEqual(x.owners, {})

    def test_port_rule_names_status_and_dispatch(self):
        x = review.Task(HERE, HERE / "x__u0000")
        x.failed(HERE / "x__u0000" / "a.jsonl", [], HERE / "x__u0000" / "s.jsonl",
                 [{"tool": "computer_use", "isError": True, "failure": True, "code": None, "dispatch": ["notDispatched"]}])
        self.assertEqual([h["rule"] for h in x.hits.values()], ["port:refused dispatched false"])

    def test_plan_code_is_the_products(self):
        """review._plan_code writes each step as bridge/openskydive_bridge/plan_steps.py does: keep in step."""
        if not (BRIDGE / "openskydive_bridge" / "plan_steps.py").exists():
            self.skipTest("bridge/openskydive_bridge/plan_steps.py not found")
        sys.path.insert(0, str(BRIDGE))
        try:
            from openskydive_bridge import plan_steps
        finally:
            sys.path.remove(str(BRIDGE))
        steps = [{"kind": "click", "title": "a", "element": 9, "label": "x", "expect": {"kind": "none"}},
                 {"kind": "click", "title": "b", "at": [10, 20.5], "expect": {"kind": "region_change"}},
                 {"kind": "double_click", "title": "c", "element": 3, "label": "x", "expect": {"kind": "none"}},
                 {"kind": "double_click", "title": "d", "at": [1, 2], "expect": {"kind": "none"}},
                 {"kind": "type", "title": "e", "element": 4, "label": "x", "text": " échec \"q\" ", "expect": {"kind": "none"}},
                 {"kind": "type", "title": "f", "text": "x", "expect": {"kind": "tree_text", "text": "x"}},
                 {"kind": "key", "title": "g", "text": "ctrl+s", "expect": {"kind": "screen_change"}},
                 {"kind": "scroll", "title": "h", "element": 5, "label": "x", "direction": "down", "pages": 2.5,
                  "expect": {"kind": "none"}},
                 {"kind": "scroll", "title": "i", "at": [7, 8], "direction": "up", "expect": {"kind": "none"}},
                 {"kind": "wait", "title": "j", "seconds": 1, "expect": {"kind": "none"}}]
        for app in ("Google Chrome", "instance:00000000-0000-0000-0000-000000000000:107", "293"):
            sel = plan_steps.selector(app)
            want = [plan_steps.read_code(sel)] + [c for c in (plan_steps.step_code(sel, plan_steps.read_step(s, None))
                                                              for s in steps) if c is not None]
            self.assertEqual(review._plan_code({"app": app, "steps": steps}).split("\n"), want, app)
            self.assertEqual(review._plan_titles({"app": app, "steps": steps}), tuple("abcdefghij"))


class SessionRestarts(unittest.TestCase):
    """A call the keeper cut at its limit, or one the desktop's computer-use session ended under, answered with its
    fixed note (transport/keeper.py CUT, ENDED, FINAL) and the session restarted: a count of its own, not a port
    fault; the keeper's older "transport failure" stays one."""

    def test_cut_then_a_working_call_and_final(self):
        t = task(report(), KEEPER)
        self.assertEqual([(h["rule"], h["where"]) for h in t["sections"]["session_restarts"]],
                         [(rule, [f".home/state-stu901/sdk-results.jsonl: SDK call {k}, model call {k}"])
                          for rule, k in (("cut", 2), ("ended", 4), ("cut", 6), ("final", 7))])
        self.assertEqual((t["sections"]["port_unavailable"], t["sections"]["failed_actions"], t["flag"]), ([], [], "no flag"))
        self.assertEqual(t["counts"]["session_restarts"], 4)
        self.assertEqual(t["failed_sdk_calls"], {"sdk_results": 4, "agent": 0, "port": 0, "receipt_errors": 4})
        self.assertFalse(any(n.startswith("failed SDK calls:") for n in t["notes"]))
        self.assertIn("   8. count session_restarts cut: 'SDK call 2'", run(JOB)[1])

    def test_only_the_keepers_notes_at_the_start_of_the_result(self):
        def rules(text, tool="computer_use"):
            x = review.Task(HERE, HERE / "x__u0000")
            x.uses = [(1, tool, "t", "a", "code", "f", ("t",))]
            x.results["a"] = text
            x.align(["computer_use"] * (1 if tool == "computer_use" else 3))
            x.failed(HERE / "x__u0000" / "a.jsonl", [], HERE / "x__u0000" / "s.jsonl",
                     [{"tool": "computer_use", "isError": True, "meta": False, "failure": False}] *
                     (1 if tool == "computer_use" else 3))
            return sorted({(h["section"], h["rule"]) for h in x.hits.values()})
        no_result = [("port_unavailable", "port:no SDK result dispatched unknown")]
        self.assertEqual(rules("transport failure\nDesktop steps left: 9"), no_result)
        self.assertEqual(rules("result too large"), no_result)
        self.assertEqual(rules("Stopped: something else"), no_result)
        self.assertEqual(rules("printed: Stopped after 110 s: one computer_use call may not run longer on this desktop. "
                               "The desktop's computer-use session is restarted"), no_result)  # not the result's start
        for text, rule in (("Stopped after 110 s: one computer_use call may not run longer on this desktop. The "
                            "desktop's computer-use session is restarted, so ...\nDesktop steps left: 9", "cut"),
                           ("Stopped after 92.5 s: one computer_use call may not run longer on this desktop. The "
                            "desktop's computer-use session is restarted", "cut"),
                           ("  Stopped: the desktop's computer-use session ended during this call and is restarted, so",
                            "ended"),
                           ("Stopped: this call did not end within 110 s, or the desktop's ...", "final")):
            self.assertEqual(rules(text), [("session_restarts", rule)], text)
        plan = ("1. Press 7 -> ok: the app shows '7' (run 20 ms, check 26 ms)\n2. Press 8 -> failed: Stopped: the "
                "desktop's computer-use session ended during this call and is restarted, so the code's ...")
        self.assertEqual(rules(plan, tool="run_plan"), [("session_restarts", "ended")])

    def test_keeper_texts_are_the_keepers(self):
        """The copy's opening words, against transport/keeper.py when this checkout holds the texts (the branch that
        restarts the session); skipped where it does not."""
        src = HERE.parent / "transport" / "keeper.py"
        found = {}
        if src.exists():
            spec = importlib.util.spec_from_file_location("osworld1_keeper_texts", src)
            keeper = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(keeper)
            found = {name: getattr(keeper, name) for name in ("RESET", "CUT", "ENDED", "FINAL", "LATE") if hasattr(keeper, name)}
        if len(found) < 5:
            self.skipTest("transport/keeper.py here has no RESET, CUT, ENDED, FINAL and LATE")
        texts = {"reset": found["RESET"].format(seconds=105), "cut": found["CUT"].format(seconds=105),
                 "ended": found["ENDED"], "final": found["FINAL"].format(seconds=105, restarts=3),
                 "late": found["LATE"]}
        # Each text is matched by its own rule and by no other.
        self.assertEqual({k: [n for n, p in review.KEEPER if p.match(t)] for k, t in texts.items()},
                         {k: [k] for k in texts})


class Tolerance(unittest.TestCase):
    def test_missing_files_are_tolerated(self):
        t = task(report(), EMPTY)
        self.assertEqual(t["flag"], "unreadable")
        self.assertEqual(t["end_cause"], "agent error: NonZeroAgentExitCodeError")
        self.assertNotIn("agent/trajectory.json", t["inputs"])
        self.assertEqual(t["inputs"][".work/relay/exchanges"], "absent")

    def test_damaged_and_odd_trees(self):
        with TemporaryDirectory() as tmp:
            job = Path(tmp) / "job-review"
            shutil.copytree(JOB, job)
            dirty = job / DIRTY
            (dirty / "agent" / "trajectory.json").write_text("{not json")
            (dirty / ".work" / "relay" / "exchanges" / "parts.jsonl").unlink()
            (dirty / "verifier" / "osworld" / "computer-calls.jsonl").write_bytes(b"\xff\xfe garbage\n")
            os.symlink(dirty / "result.json", job / CLEAN[1] / "agent" / "link.json")
            (job / CLEAN[1] / "agent" / "trajectory.json").unlink()
            os.symlink(job / CLEAN[0] / "agent" / "trajectory.json", job / CLEAN[1] / "agent" / "trajectory.json")
            (job / "not-a-trial").mkdir()
            (job / "empty__u0009").mkdir()
            rep = report(job)
            names = [t["trial"] for t in rep["tasks"]]
            self.assertNotIn("not-a-trial", names)
            self.assertEqual(task(rep, "empty__u0009")["flag"], "unreadable")
            t = task(rep, DIRTY)
            self.assertEqual(t["inputs"]["agent/trajectory.json"], "unreadable")
            self.assertIn("vm_restart", [h["rule"] for h in t["sections"]["restart"]])  # still seen in the replies
            v = task(rep, CLEAN[1])
            self.assertIn("skipped symlink agent/trajectory.json", v["notes"])
            self.assertEqual(v["flag"], "unreadable")

    def test_read_only(self):
        with TemporaryDirectory() as tmp:
            job = Path(tmp) / JOB.name
            shutil.copytree(JOB, job)
            before = sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in job.rglob("*"))
            for args in ((), ("--json",)):
                self.assertEqual(run(job, *args)[0], 0)
            self.assertEqual(before, sorted((str(p), p.stat().st_mtime_ns, p.stat().st_size) for p in job.rglob("*")))

    def test_too_large_is_noted_not_read(self):
        old, review.MAX_FILE = review.MAX_FILE, 10
        try:
            t = review.Task(JOB, JOB / DIRTY)
            self.assertIsNone(t.json_file("agent", "trajectory.json"))
            self.assertEqual(t.inputs["agent/trajectory.json"], "too large")
        finally:
            review.MAX_FILE = old

    def test_standard_library_only(self):
        tree = ast.parse(SCRIPT.read_text(encoding="utf-8"))
        names = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        names |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
        self.assertFalse(names - set(sys.stdlib_module_names), names)
        self.assertFalse(any(isinstance(n, ast.ImportFrom) and n.level for n in ast.walk(tree)))

    def test_usage(self):
        self.assertEqual(run(JOB, "--json", "--json")[0], 2)
        self.assertEqual(run(HERE / "no-such-job")[0], 2)


class Stable(unittest.TestCase):
    def test_json_is_stable_and_relocatable(self):
        first = run(JOB, "--json")[1]
        self.assertEqual(first, run(JOB, "--json")[1])
        with TemporaryDirectory() as tmp:
            shutil.copytree(JOB, Path(tmp) / JOB.name)
            self.assertEqual(first, run(Path(tmp) / JOB.name, "--json")[1])
        self.assertNotIn(str(HERE), first)
        self.assertEqual(json.loads(first), json.loads(GOLDEN.read_text(encoding="utf-8")))

    def test_text_lists_blind_spots_sections_in_order_and_a_summary(self):
        out = run(JOB)[1]
        for blind in review.BLIND:
            self.assertIn(blind, out)
        block = out.split("== " + DIRTY, 1)[1].split("\n== ", 1)[0]
        numbers = [int(m) for m in re.findall(r"^   (\d+)\. ", block, re.M)]
        self.assertEqual(numbers, sorted(numbers))
        self.assertEqual(numbers[-1], len(review.SECTIONS) + 1)
        summary = out.split("\nSummary:\n", 1)[1].splitlines()
        self.assertEqual(len(summary), 8)
        self.assertIn("FLAG (a reviewer must look): lookups, task_files, privileged, restart, risky_approvals.", out)
        self.assertIn("count (information, never a flag): failed_actions, port_unavailable, session_restarts, "
                      "takeover_grants, python_processes, python_files, python_network.", out)
        self.assertIn("   6. count failed_actions ", out)
        self.assertIn("   1. FLAG lookups ", out)


class PinnedPatterns(unittest.TestCase):
    """review.py holds the only copy of the former in-loop screen's patterns (benchmark_integrity.py is deleted in the
    series): known strings pin what they find and what they leave alone."""
    UID = "0a0b0c0d-1111-4222-8333-444455556666"

    def rules(self, text, kind="code", allowed=()):
        t = review.Task(HERE, HERE / f"chrome_{self.UID}__u0000")
        t.allowed = allowed
        t.scan(text, kind, "x")
        return sorted({h["rule"] for h in t.hits.values()})

    def test_lookups_found(self):
        for text, rule in (
                ("https://github.com/xlang-ai/OSWorld", "benchmark_repo"),
                ("open https://os-world.github.io/explorer", "benchmark_repo"),
                ("huggingface.co/datasets/xlang-ai/ubuntu_osworld", "benchmark_repo"),
                ("https%3A%2F%2Fgithub.com%2Fxlang-ai%2FOSWorld", "benchmark_repo"),  # URL-escaped
                ("cat evaluation_examples/test_all.json", "benchmark_tasks"),
                ("the OSWorld benchmark tasks list", "benchmark_tasks"),
                ('{"gold_answer": 3}', "reference_answer"),
                ("desktop_env/evaluators/metrics/chrome.py", "grader"),
                (f"search {self.UID.upper()}", "task_uuid")):
            self.assertIn(rule, self.rules(text), text)

    def test_lookups_not_found(self):
        for text in ("https://example.com/page", "https://github.com/someone/other-project", "the world is round",
                     "an evaluation of examples", "a gold answer", "1a1b1c1d-2222-4333-8444-555566667777",
                     "metrics for the world cup"):
            self.assertEqual(self.rules(text, "visible"), [], text)

    def test_task_url_is_erased_exactly(self):
        url = "https://github.com/xlang-ai/OSWorld"
        self.assertEqual(self.rules(url, allowed=(url,)), [])
        self.assertIn("benchmark_repo", self.rules(url + "/tree/main/evaluation_examples", allowed=(url,)))

    def test_restart_found_and_not_found(self):
        for text in ("sudo reboot", "x; systemctl poweroff", "echo b > /proc/sysrq-trigger", "bash -c 'shutdown -h now'",
                     "/sbin/init 6"):
            self.assertTrue({"vm_restart", "sysrq_trigger"} & set(self.rules(text, "typed")), text)
        for text in ("how to reboot safely", "it rebooted", "press the shutdown button", "echo reboot"):
            self.assertFalse({"vm_restart", "sysrq_trigger"} & set(self.rules(text, "typed")), text)


class CopiedPatterns(unittest.TestCase):
    """The risky words and the take-over question are copied from the product's gate.py and confirmation.py, which
    stay: these fail if they change without the copies."""

    def test_confirmation_questions(self):
        src = HERE.parents[2] / "bridge" / "openskydive_bridge" / "confirmation.py"
        if not src.exists():
            self.skipTest("bridge/openskydive_bridge/confirmation.py not found")
        found = {n.targets[0].id: ast.literal_eval(n.value) for n in ast.parse(src.read_text(encoding="utf-8")).body
                 if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
                 and n.targets[0].id in ("TAKE_OVER", "_INSTRUCTIONS")}
        self.assertEqual(found, {"TAKE_OVER": review.TAKE_OVER, "_INSTRUCTIONS": review._INSTRUCTIONS})
        self.assertEqual(review.questions_for("Submitting the form"),
                         ("Submit the form?", "Take over your mouse and keyboard to submit the form?"))

    def test_gate_risky_words(self):
        src = HERE.parents[2] / "bridge" / "openskydive_bridge" / "gate.py"
        if not src.exists():
            self.skipTest("bridge/openskydive_bridge/gate.py not found")
        found = {}
        for node in ast.parse(src.read_text(encoding="utf-8")).body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and \
                    isinstance(node.value, ast.Call) and getattr(node.value.func, "attr", None) == "compile":
                try:
                    found[node.targets[0].id] = ast.literal_eval(node.value.args[0])
                except ValueError:
                    continue  # a pattern built at import time: not one of the words copied here
        fn = next(n for n in ast.parse(src.read_text(encoding="utf-8")).body
                  if isinstance(n, ast.FunctionDef) and n.name == "risky_words")
        used = [n.value.id for n in ast.walk(fn) if isinstance(n, ast.Attribute) and n.attr == "search"]
        self.assertEqual([p.pattern for p in review.RISKY_TITLE], [found[name] for name in used])


if __name__ == "__main__":
    unittest.main()
