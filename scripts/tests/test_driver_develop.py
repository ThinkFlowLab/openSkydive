"""scripts/driver_develop.py: what a newer driver commit means for each of our patches."""

import contextlib
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import driver_develop  # noqa: E402


def git(*args: str, cwd: Path) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class NewerCommit(unittest.TestCase):
    """A stand-in driver with three files, a patch for each, and a newer commit."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="driver-develop-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.repo = self.tmp / "cu"
        self.repo.mkdir()
        self.patches = []
        git("init", "-q", cwd=self.repo)
        git("config", "core.autocrlf", "false", cwd=self.repo)
        for name in "abc":
            self.write(name, "old")
        self.pin = self.commit("pinned")
        for number, name in enumerate("abc", 1):
            self.write(name, "new")
            patch = self.tmp / f"000{number}-{name}.patch"
            patch.write_bytes(("What: a test.\n\n" + git("diff", cwd=self.repo) + "\n").encode())
            self.patches.append(patch)
            git("checkout", "-q", "--", ".", cwd=self.repo)

    def write(self, name: str, middle: str) -> None:
        (self.repo / f"{name}.py").write_bytes(f"one\ntwo\n{middle}\nfour\nfive\n".encode())

    def commit(self, title: str) -> str:
        git("add", ".", cwd=self.repo)
        git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", title, cwd=self.repo)
        return git("rev-parse", "HEAD", cwd=self.repo)

    def test_each_patch_is_sorted_by_what_the_newer_commit_did(self):
        self.write("b", "new")
        self.write("c", "something else")
        newer = self.commit("upstream took b and changed c")
        found = driver_develop.sort_patches(self.repo, newer, self.patches)
        self.assertEqual({name: state for name, (state, _) in found.items()},
                         {"0001-a.patch": "applies", "0002-b.patch": "upstream has it", "0003-c.patch": "conflict"})
        self.assertIn("c.py", found["0003-c.patch"][1])
        self.assertEqual(git("status", "--porcelain", cwd=self.repo), "", "the checkout is not touched")

    def test_the_report_names_the_commits_and_every_patch_to_look_at(self):
        self.write("b", "new")
        self.write("c", "something else")
        newer = self.commit("upstream took b and changed c")
        report = driver_develop.report(self.repo, self.pin, newer, self.patches)
        self.assertIn("upstream took b and changed c", report)
        self.assertIn("0002-b.patch", report)
        self.assertIn("0003-c.patch", report)
        self.assertNotIn("0001-a.patch", report)
        self.assertIn("1 of 3 patches apply", report)

    def test_a_commit_title_cannot_leave_its_code_block(self):
        self.write("a", "other")
        newer = self.commit("~~~~ @someone")
        report = driver_develop.report(self.repo, self.pin, newer, self.patches)
        block = report.split("~~~~text\n")[1].split("\n~~~~")[0]
        self.assertIn("@someone", block)
        self.assertEqual(report.count("~~~~"), 2)

    def test_a_long_report_is_cut(self):
        for number in range(driver_develop.MOST_COMMITS + 2):
            git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", f"change {number}", cwd=self.repo)
        report = driver_develop.report(self.repo, self.pin, git("rev-parse", "HEAD", cwd=self.repo), self.patches)
        self.assertEqual(sum("change " in line for line in report.splitlines()), driver_develop.MOST_COMMITS)
        self.assertIn("and 2 more", report)

    def test_there_is_no_report_when_the_pin_is_the_newest_commit(self):
        self.assertEqual(driver_develop.report(self.repo, self.pin, self.pin, self.patches), "")

    def run_main(self, *arguments: str) -> "tuple[int, str]":
        said = io.StringIO()
        with (mock.patch.object(driver_develop.cup, "driver_ref", return_value=self.pin),
              mock.patch.object(driver_develop.cup, "PATCHES", self.tmp),
              contextlib.redirect_stdout(said), contextlib.redirect_stderr(io.StringIO())):
            return driver_develop.main(["driver_develop.py", *arguments]), said.getvalue()

    def test_the_command_reports_on_the_commit_that_is_checked_out(self):
        self.assertEqual(self.run_main(str(self.repo)), (0, ""))
        self.write("c", "something else")
        self.commit("upstream changed c")
        code, said = self.run_main(str(self.repo))
        self.assertEqual(code, 0)
        self.assertIn("2 of 3 patches apply", said)

    def test_the_command_needs_one_checkout(self):
        self.assertEqual(self.run_main(), (2, ""))


if __name__ == "__main__":
    unittest.main()
