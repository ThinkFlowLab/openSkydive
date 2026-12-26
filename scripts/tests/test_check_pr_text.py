"""Runs scripts/check_pr_text.py on pull request events, as the pr-text job does."""

import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "check_pr_text.py"
TEMPLATE = (ROOT / ".github" / "pull_request_template.md").read_text(encoding="utf-8")
TITLE = "[Fix] Grey out the mic and say so when voice is not available"
HEADINGS = re.findall(r"(?m)^## (.+)$", TEMPLATE)
ANSWER = "It does one thing."
AI_LINE = "- AI tools used: none"
TESTS_BOX = "- [ ] `scripts/test.sh` passes on my machine."
HOW = "## How I checked it"


def filled() -> str:
    """The repository's own template with every section answered, as a careful author leaves it."""
    text = re.sub(r"(?s)<!--.*?-->", "", TEMPLATE)
    text = re.sub(r"(?m)^(## .+)$", rf"\1\n\n{ANSWER}", text)
    return re.sub(r"(?m)(AI tools used:)\s*$", r"\1 none", text)


def with_how(section: str) -> str:
    """A filled description whose "How I checked it" section is `section`."""
    return re.sub(rf"(?s){HOW}.*?(?=\n## )", lambda _: section, filled())


class Checked(unittest.TestCase):
    def check(self, title: str, body: object) -> subprocess.CompletedProcess:
        folder = tempfile.TemporaryDirectory(prefix="pr-text-")
        self.addCleanup(folder.cleanup)
        event = Path(folder.name) / "event.json"
        pull = {"title": title, "body": body, "draft": False, "user": {"login": "someone", "type": "User"}}
        event.write_text(json.dumps({"action": "opened", "pull_request": pull}), encoding="utf-8")
        return subprocess.run([sys.executable, "-I", str(SCRIPT), str(event)], capture_output=True, text=True)

    def problems(self, title: str, body: object) -> list[str]:
        result = self.check(title, body)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        return [line for line in result.stdout.splitlines() if re.match(r"\d+\. ", line)]

    def one_problem(self, title: str, body: object, words: str) -> None:
        found = self.problems(title, body)
        self.assertEqual(len(found), 1, found)
        self.assertIn(words, found[0])

    def passes(self, title: str, body: object) -> None:
        result = self.check(title, body)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


class AFilledTemplate(Checked):
    def test_passes_and_has_no_box_to_tick(self):
        self.assertIn(AI_LINE, filled())
        self.assertNotRegex(filled(), r"\[[ xX]\]")
        self.passes(TITLE, filled())

    def test_passes_with_windows_line_endings(self):
        self.passes(TITLE, filled().replace("\n", "\r\n"))

    def test_passes_with_a_tool_named(self):
        self.passes(TITLE, filled().replace("used: none", "used: Muse, for the test"))

    def test_passes_with_a_tests_box_open_or_ticked(self):
        for box in (TESTS_BOX, TESTS_BOX.replace("[ ]", "[x]")):
            self.passes(TITLE, filled().replace(AI_LINE, f"{box}\n{AI_LINE}"))

    def test_every_title_prefix_passes(self):
        for prefix in ("[Fix]", "[Feat]", "[Docs]", "[CI]", "[Chore]"):
            self.passes(f"{prefix} Say what changes", filled())


class TheTitle(Checked):
    def test_another_grammar_is_one_problem_that_names_the_prefixes(self):
        for title in ("fix: grey out the mic", "Grey out the mic", "[Fix]", "[Fix]Grey out the mic",
                      "[Bug] Grey out the mic", "[fix] Grey out the mic", "Re: [Fix] Grey out the mic"):
            self.one_problem(title, filled(), "[Fix], [Feat], [Docs], [CI] or [Chore]")

    def test_the_pull_request_s_own_words_are_never_printed(self):
        body = filled() + "\n## ::error::in a heading\n\n::error::in a section\n"
        result = self.check("::error::in the title", body.replace(AI_LINE, "::error::in the checklist"))
        self.assertEqual(result.returncode, 1)
        self.assertNotIn("::error::", result.stdout + result.stderr)


class TheSections(Checked):
    def test_a_heading_that_was_removed_is_named(self):
        self.one_problem(TITLE, filled().replace(f"## Not in this PR\n\n{ANSWER}", ""), '"Not in this PR" is missing')

    def test_the_untouched_template_names_every_section_and_the_ai_tools_line(self):
        found = self.problems(TITLE, TEMPLATE)
        for heading in HEADINGS:
            self.assertTrue(any(f'"{heading}" is not filled in' in line for line in found), (heading, found))
        self.assertEqual(len(found), len(HEADINGS) + 1, found)

    def test_a_section_left_with_only_the_template_s_own_bullets_is_not_filled_in(self):
        self.one_problem(TITLE, filled().replace(f"{HOW}\n\n{ANSWER}", HOW), '"How I checked it" is not filled in')

    def test_one_of_the_template_s_bullets_left_empty_is_not_an_answer(self):
        self.one_problem(TITLE, with_how(f"{HOW}\n\n- Not checked:\n"), '"How I checked it" is not filled in')

    def test_a_section_with_nothing_under_it_is_not_filled_in(self):
        self.one_problem(TITLE, with_how(f"{HOW}\n"), '"How I checked it" is not filled in')

    def test_a_section_answered_as_a_task_list_is_filled_in(self):
        self.passes(TITLE, with_how(f"{HOW}\n\n- [x] ran scripts/test.sh, 65 tests OK\n- [ ] Windows\n"))

    def test_a_bullet_of_the_template_with_an_answer_is_filled_in(self):
        self.passes(TITLE, with_how(f"{HOW}\n\n- Tried on: macOS 15\n- Not checked:\n"))

    def test_a_checklist_under_the_last_heading_is_not_its_answer(self):
        last = HEADINGS[-1]
        self.one_problem(TITLE, filled().replace(f"## {last}\n\n{ANSWER}", f"## {last}"), f'"{last}" is not filled in')

    def test_a_heading_written_twice_is_filled_in_when_either_has_an_answer(self):
        empty_first = filled().replace(f"## Why\n\n{ANSWER}", "## Why")
        self.passes(TITLE, filled() + "\n## Why\n")
        self.passes(TITLE, empty_first + f"\n## Why\n\n{ANSWER}\n")
        self.one_problem(TITLE, empty_first + "\n## Why\n", '"Why" is not filled in')

    def test_a_task_list_answer_under_the_last_heading_is_filled_in(self):
        last = HEADINGS[-1]
        self.passes(TITLE, filled().replace(f"## {last}\n\n{ANSWER}", f"## {last}\n\n- [x] No, nothing changes"))

    def test_an_answer_that_uses_the_checklist_s_words_is_filled_in(self):
        for answer in ("`scripts/test.sh` passes: 65 tests OK", "- `scripts/test.sh` passes on macOS 15"):
            self.passes(TITLE, with_how(f"{HOW}\n\n{answer}\n"))

    def test_a_box_answer_with_the_checklist_s_words_inside_it_is_filled_in(self):
        self.passes(TITLE, with_how(f"{HOW}\n\n- [x] macOS 15: `scripts/test.sh` passes\n"))

    def test_a_tests_box_is_not_the_last_heading_s_answer(self):
        last = HEADINGS[-1]
        for box in (TESTS_BOX, TESTS_BOX.replace("[ ]", "[x]"), "- [ ] `scripts/test.sh` passes"):
            body = filled().replace(f"## {last}\n\n{ANSWER}", f"## {last}").replace(AI_LINE, f"{box}\n{AI_LINE}")
            self.one_problem(TITLE, body, f'"{last}" is not filled in')

    def test_the_checklist_moved_under_another_heading_is_not_its_answer(self):
        body = with_how("").replace(AI_LINE, "") + f"\n{HOW}\n\n{TESTS_BOX}\n{AI_LINE}\n"
        self.one_problem(TITLE, body, '"How I checked it" is not filled in')

    def test_no_description_at_all_is_reported_and_does_not_crash(self):
        for body in (None, ""):
            found = self.problems(TITLE, body)
            self.assertEqual(len(found), len(HEADINGS) + 1, found)
            self.assertIn("is missing", found[0])


class TheAiToolsLine(Checked):
    def test_a_deleted_line_is_asked_for(self):
        self.one_problem(TITLE, filled().replace(AI_LINE, ""), "AI tools used:")

    def test_an_answer_only_in_the_template_s_comment_is_asked_for(self):
        body = filled().replace("used: none", "used: <!-- none, or which and for what -->")
        self.one_problem(TITLE, body, "AI tools used:")

    def test_the_answer_is_on_the_same_line(self):
        self.one_problem(TITLE, filled().replace("used: none", "used:\n\nSome other words."), "AI tools used:")

    def test_a_description_with_the_line_inside_a_box_passes(self):
        for mark in (" ", "x"):
            line = f"- [{mark}] I read every line of the diff. AI tools used: none"
            self.passes(TITLE, filled().replace(AI_LINE, line))

    def test_the_line_inside_a_box_is_not_the_last_heading_s_answer(self):
        last = HEADINGS[-1]
        for mark in (" ", "x"):
            line = f"- [{mark}] I read every line of the diff. AI tools used: none"
            body = filled().replace(AI_LINE, line).replace(f"## {last}\n\n{ANSWER}", f"## {last}")
            self.one_problem(TITLE, body, f'"{last}" is not filled in')


class TheReport(Checked):
    def test_problems_are_numbered_and_followed_by_where_the_rules_are(self):
        result = self.check("wip", TEMPLATE)
        numbered = [line for line in result.stdout.splitlines() if re.match(r"\d+\. ", line)]
        self.assertEqual([line.split(".")[0] for line in numbered], [str(n) for n in range(1, len(numbered) + 1)])
        self.assertIn("Title:", numbered[0])
        self.assertIn(f'"{HEADINGS[0]}"', numbered[1])
        self.assertIn("CONTRIBUTING.md", result.stdout.splitlines()[-1])

    def test_a_good_pull_request_says_so(self):
        result = self.check(TITLE, filled())
        self.assertIn("follow the template", result.stdout)
        self.assertNotIn("CONTRIBUTING.md", result.stdout)


if __name__ == "__main__":
    unittest.main()
