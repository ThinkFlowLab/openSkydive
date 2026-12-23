"""Offline checks of the Background test's verdicts (no window, no input, no cloud): python3 qa/live/background_selftest.py"""
import unittest
from dataclasses import replace

from background_rules import FORM_GOAL, Evidence, Verdict, judge, scripted_code

FRONT, TARGET = 10, 20
GOOD = Evidence(case="task", system="darwin", front_pid=FRONT, target_pid=TARGET, ready=True, ending="done",
                form=dict(FORM_GOAL), fronts=(FRONT,) * 20, focus_losses=0,
                pointer_moves=0, typed="a", received="a", takeovers=0, paused=None)


class Rules(unittest.TestCase):
    def verdict(self, **changes):
        return judge(replace(GOOD, **changes))

    def test_a_finished_form_with_the_front_window_left_alone_passes(self):
        self.assertEqual(self.verdict(), (Verdict.PASS, ()))

    def test_the_target_seen_in_front_fails_and_is_named(self):
        verdict, why = self.verdict(fronts=(FRONT,) * 19 + (TARGET,))
        self.assertEqual(verdict, Verdict.FAIL)
        self.assertEqual(why, ("the target came to the front (1 of 20 samples)",))

    def test_another_app_in_front_fails(self):
        self.assertEqual(self.verdict(fronts=(FRONT,) * 19 + (99,)),
                         (Verdict.FAIL, ("another app came to the front (1 of 20 samples)",)))

    def test_a_focus_loss_between_two_samples_fails(self):
        self.assertEqual(self.verdict(focus_losses=1),
                         (Verdict.FAIL, ("the front window lost the keyboard focus 1 time(s)",)))

    def test_a_moved_pointer_fails(self):
        self.assertEqual(self.verdict(pointer_moves=3), (Verdict.FAIL, ("the mouse pointer moved 3 time(s)",)))

    def test_an_unfinished_form_names_what_differs(self):
        self.assertEqual(self.verdict(form={**FORM_GOAL, "name": "Adax"}),
                         (Verdict.FAIL, ("form name is 'Adax', expected 'Ada'",)))

    def test_an_empty_form_fails_on_every_field(self):
        self.assertEqual(len(self.verdict(form={})[1]), len(FORM_GOAL))

    def test_an_agent_that_did_not_finish_fails_even_with_the_form_right(self):
        self.assertEqual(self.verdict(ending="timeout"), (Verdict.FAIL, ("the task ended with timeout",)))

    def test_a_takeover_question_fails(self):
        self.assertEqual(self.verdict(takeovers=2),
                         (Verdict.FAIL, ("it asked 2 time(s) to take over the mouse and keyboard",)))

    def test_a_pause_fails_because_background_does_not_pause_for_typing(self):
        self.assertEqual(self.verdict(case="typing", typed="abc", received="abc", paused="you typed"),
                         (Verdict.FAIL, ("the task paused: you typed",)))

    def test_typing_that_did_not_all_reach_the_front_window_fails(self):
        self.assertEqual(self.verdict(case="typing", typed="abc", received="ac"),
                         (Verdict.FAIL, ("the front window got 'ac', the script typed 'abc'",)))

    def test_text_of_the_agents_in_the_front_window_fails(self):
        self.assertEqual(self.verdict(received="aAda"),
                         (Verdict.FAIL, ("the front window got 'aAda', the script typed 'a'",)))

    def test_the_typing_case_without_any_typing_proves_nothing(self):
        self.assertEqual(self.verdict(case="typing"), (Verdict.INVALID, ("the script typed nothing",)))

    def test_windows_that_were_not_set_up_are_no_result(self):
        self.assertEqual(self.verdict(ready=False), (Verdict.INVALID, ("the windows were not in place",)))

    def test_a_front_app_that_could_not_be_read_is_no_result(self):
        for fronts in ((), (None,) * 11 + (FRONT,) * 9):
            self.assertEqual(self.verdict(fronts=fronts)[0], Verdict.INVALID)
        self.assertEqual(self.verdict(fronts=(None,) * 10 + (FRONT,) * 10)[0], Verdict.PASS)

    def test_act_must_bring_the_target_forward(self):
        moved = (FRONT, TARGET, TARGET, TARGET)
        for system in ("darwin", "win32"):
            act = dict(case="act", system=system)
            self.assertEqual(self.verdict(**act, fronts=moved, focus_losses=1, form={}), (Verdict.PASS, ()))
            self.assertEqual(self.verdict(**act), (Verdict.FAIL, ("Act did not bring the target to the front",)))

    def test_on_linux_every_input_is_asked_about_and_nothing_is_done_without(self):
        asked = dict(system="linux", takeovers=4, form={})
        self.assertEqual(self.verdict(**asked), (Verdict.PASS, ()))
        self.assertEqual(self.verdict(**{**asked, "form": {"name": "Ada"}}),
                         (Verdict.FAIL, ("form name is 'Ada', expected None",)))
        self.assertEqual(self.verdict(**{**asked, "takeovers": 0}),
                         (Verdict.FAIL, ("it never asked to take over the mouse and keyboard",)))

    def test_scripted_steps_reach_the_app_only_through_app_and_element(self):
        for system in ("darwin", "win32", "linux"):
            steps = scripted_code("O'Hara \"Browser\"", (12, 34), system)
            for _, code in steps:
                compile(code, "step", "exec")
                self.assertNotRegex(code, r"computer\.(?!app\()")
        self.assertIn("app.click(at=(12, 34), window=0)", steps[3][1])


if __name__ == "__main__":
    unittest.main()
