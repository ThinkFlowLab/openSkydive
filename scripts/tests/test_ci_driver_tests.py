"""A bridge test that needs the driver runs in a CI job that has it, or CI fails (scripts/ci_driver_tests.py)."""
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("ci_driver_tests", ROOT / "scripts" / "ci_driver_tests.py")
assert SPEC is not None and SPEC.loader is not None
ci_driver_tests = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ci_driver_tests)

NO_DRIVER = "could not import 'computer_use_agent': No module named 'computer_use_agent'"


def report(*skips: tuple[str, str, str]) -> str:
    cases = "".join(f'<testcase classname="{where}" name="{name}"><skipped type="pytest.skip" message="{why}">x</skipped></testcase>'
                    for where, name, why in skips)
    return f'<testsuites><testsuite><testcase classname="tests.test_gate" name="test_ran"/>{cases}</testsuite></testsuites>'


class DriverTests(unittest.TestCase):
    def test_a_test_skipped_for_the_driver_in_a_file_no_job_runs_is_told(self) -> None:
        for why in (NO_DRIVER, "could not import 'openjiuwen': No module named 'openjiuwen'",
                    "the jiuwen agent needs computer-use; CI installs only .[dev,mcp]"):
            with self.subTest(why):
                [lost] = ci_driver_tests.never_run(report(("tests.test_new", "test_x[1]", why)), ["test_kept_driver.py"])
                self.assertTrue(lost.startswith("tests.test_new.test_x[1]"))

    def test_a_whole_file_that_was_skipped_is_told(self) -> None:
        self.assertEqual(len(ci_driver_tests.never_run(report(("", "tests.test_new", NO_DRIVER)), [])), 1)

    def test_a_file_that_runs_elsewhere_and_other_reasons_are_not_told(self) -> None:
        skips = report(("tests.test_kept_driver", "test_x", NO_DRIVER), ("", "tests.test_context_full", NO_DRIVER),
                       ("tests.test_start_menu", "test_y", "reads the Start menu of Windows"),
                       ("tests.test_local_words", "test_z", "could not import 'numpy': No module named 'numpy'"))
        self.assertEqual(ci_driver_tests.never_run(skips, ["test_kept_driver.py", "test_context_full.py"]), [])

    def test_the_files_that_ask_for_the_driver_are_listed(self) -> None:
        files = ci_driver_tests.files()
        for name in ("test_jiuwen_agent.py", "test_kept_driver.py", "test_screenshot_requests.py", "test_watch_area.py"):
            self.assertIn(name, files)
        self.assertNotIn("test_gate.py", files)


if __name__ == "__main__":
    unittest.main()
