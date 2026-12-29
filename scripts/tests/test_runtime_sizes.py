"""Tests scripts/runtime_sizes.py on small fake runtimes in the Windows and the POSIX layout and on hand-built rows."""

import contextlib
import importlib.util
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "runtime_sizes.py"
sys.path.insert(0, str(SCRIPT.parent))

from prune_runtime import MIB, Layout  # noqa: E402
from runtime_sizes import (  # noqa: E402
    ROOT_FILES,
    SHOWN,
    STDLIB,
    Row,
    append_markdown,
    main,
    markdown_table,
    measure,
    system_name,
    text_table,
)

# The base install, never a virtual environment, so only the root check refuses it.
BASE_PYTHON = Path(sys.base_prefix) / ("python.exe" if os.name == "nt" else "bin/python3")

SP_WINDOWS = "Lib/site-packages"
SP_POSIX = "lib/python3.12/site-packages"

# Sizes in bytes; each test runtime is built from such a map.
WINDOWS_FILES = {
    f"{SP_WINDOWS}/numpy/__init__.py": 300,
    f"{SP_WINDOWS}/numpy/_core/multiarray.pyd": 5000,
    f"{SP_WINDOWS}/numpy-2.3.0.dist-info/RECORD": 40,
    f"{SP_WINDOWS}/six.py": 70,
    f"{SP_WINDOWS}/certifi/cacert.pem": 900,
    "Lib/json/__init__.py": 200,
    "Lib/os.py": 100,
    "Lib/__pycache__/os.cpython-312.pyc": 150,
    "DLLs/_ssl.pyd": 1200,
    "DLLs/libssl-3.dll": 800,
    "python.exe": 60,
    "python312.dll": 4000,
    "LICENSE.txt": 10,
}
POSIX_FILES = {
    f"{SP_POSIX}/numpy/__init__.py": 300,
    f"{SP_POSIX}/pandas/core/frame.py": 2000,
    "lib/python3.12/json/__init__.py": 200,
    "lib/python3.12/lib-dynload/_ssl.cpython-312-x86_64-linux-gnu.so": 700,
    "lib/libncursesw.so.6": 400,
    "bin/python3.12": 3000,
    "share/man/man1/python3.12.1": 30,
}


def write_sized(root: Path, files: dict[str, int]) -> None:
    for rel, size in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)


def by_name(rows: list[Row]) -> dict[str, Row]:
    return {row.name: row for row in rows}


class FakeRuntime(unittest.TestCase):
    windows = True

    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="runtime-sizes-")).resolve()
        self.addCleanup(shutil.rmtree, self.base, True)
        self.root = self.base / "runtime"
        if self.windows:
            self.files = dict(WINDOWS_FILES)
            self.sp = self.root / SP_WINDOWS
            self.layout = Layout(
                root=self.root,
                stdlib=self.root / "Lib",
                site_packages=self.sp,
                include=self.root / "include",
                scripts=self.root / "Scripts",
                python=self.root / "python.exe",
                windows=True,
            )
        else:
            self.files = dict(POSIX_FILES)
            self.sp = self.root / SP_POSIX
            self.layout = Layout(
                root=self.root,
                stdlib=self.root / "lib/python3.12",
                site_packages=self.sp,
                include=self.root / "include/python3.12",
                scripts=self.root / "bin",
                python=self.root / "bin/python3",
                windows=False,
            )
        write_sized(self.root, self.files)

    def add(self, files: dict[str, int]) -> None:
        self.files.update(files)
        write_sized(self.root, files)

    def link(self, path: Path, target: Path) -> None:
        try:
            path.symlink_to(target, target_is_directory=target.is_dir())
        except OSError as error:
            self.skipTest(f"this system cannot make symlinks: {error}")

    def total(self, prefix: str) -> int:
        return sum(size for rel, size in self.files.items() if rel.startswith(prefix))


class WindowsLayout(FakeRuntime):
    windows = True

    def test_each_site_packages_entry_is_one_row(self) -> None:
        rows = by_name(measure(self.layout))
        self.assertEqual(rows["numpy"], Row("numpy", 5300, 2))
        self.assertEqual(rows["numpy-2.3.0.dist-info"], Row("numpy-2.3.0.dist-info", 40, 1))
        self.assertEqual(rows["six.py"], Row("six.py", 70, 1))
        self.assertEqual(rows["certifi"], Row("certifi", 900, 1))

    def test_the_standard_library_is_one_row_without_site_packages(self) -> None:
        rows = by_name(measure(self.layout))
        self.assertEqual(rows[STDLIB], Row(STDLIB, 450, 3))

    def test_other_folders_and_root_files_have_their_own_rows(self) -> None:
        rows = by_name(measure(self.layout))
        self.assertEqual(rows["DLLs/"], Row("DLLs/", 2000, 2))
        self.assertEqual(rows[ROOT_FILES], Row(ROOT_FILES, 4070, 3))

    def test_rows_are_ordered_largest_first(self) -> None:
        sizes = [row.size for row in measure(self.layout)]
        self.assertEqual(sizes, sorted(sizes, reverse=True))
        self.assertEqual(measure(self.layout)[0].name, "numpy")

    def test_every_file_is_in_one_row_and_the_rows_add_up_to_the_total(self) -> None:
        rows = measure(self.layout)
        self.assertEqual(sum(row.size for row in rows), sum(self.files.values()))
        self.assertEqual(sum(row.files for row in rows), len(self.files))
        self.assertEqual(len({row.name for row in rows}), len(rows))

    def test_the_table_shows_twenty_rows_then_the_rest_and_the_total(self) -> None:
        self.add({f"{SP_WINDOWS}/pkg{i:02d}/__init__.py": 10 + i for i in range(25)})
        rows = measure(self.layout)
        lines = text_table(rows).splitlines()
        body = lines[1:]
        self.assertEqual(len(body), SHOWN + 2)
        shown_names = [line.split(maxsplit=2)[2] for line in body[:SHOWN]]
        self.assertEqual(shown_names, [row.name for row in rows[:SHOWN]])
        rest = rows[SHOWN:]
        rest_mib, rest_files, rest_name = body[SHOWN].split(maxsplit=2)
        self.assertEqual(rest_name, f"{len(rest)} more rows")
        self.assertEqual(int(rest_files), sum(row.files for row in rest))
        self.assertAlmostEqual(float(rest_mib), sum(row.size for row in rest) / MIB, places=2)
        total_mib, total_files, total_name = body[SHOWN + 1].split(maxsplit=2)
        self.assertEqual(total_name, "total")
        self.assertEqual(int(total_files), len(self.files))
        self.assertAlmostEqual(float(total_mib), sum(self.files.values()) / MIB, places=2)

    def test_the_markdown_table_shows_twenty_rows_then_the_rest_and_the_bold_total(self) -> None:
        self.add({f"{SP_WINDOWS}/pkg{i:02d}/__init__.py": 10 + i for i in range(25)})
        lines = markdown_table(measure(self.layout), "Windows AMD64").splitlines()
        heading = ["### Agent runtime sizes on Windows AMD64", "", "| MiB | Files | Part |", "| ---: | ---: | :--- |"]
        self.assertEqual(lines[:4], heading)
        body = lines[4:]
        names = [line.split(" | ")[2].removesuffix(" |") for line in body[:SHOWN]]
        expected = [ROOT_FILES, "DLLs/", "certifi", STDLIB, "six.py", "numpy-2.3.0.dist-info"]
        self.assertEqual(names, ["numpy", *expected, *[f"pkg{i:02d}" for i in range(24, 11, -1)]])
        self.assertEqual(body[0], "| 0.01 | 2 | numpy |")
        self.assertEqual(body[SHOWN], "| 0.00 | 12 | 12 more rows |")
        total = sum(self.files.values()) / MIB
        self.assertEqual(body[SHOWN + 1], f"| **{total:.2f}** | **{len(self.files)}** | **total** |")
        self.assertEqual(body[SHOWN + 2 :], [""])

    def test_a_short_table_says_no_rows_are_left(self) -> None:
        body = text_table(measure(self.layout)).splitlines()[1:]
        self.assertEqual(body[-2].split(maxsplit=2)[1:], ["0", "0 more rows"])


class TableNumbers(unittest.TestCase):
    """Both tables on hand-built rows of whole MiB, so a wrong unit or sum changes what they print."""

    rows: list[Row] = [Row(f"p{i:02d}", (30 - i) * MIB, 2) for i in range(25)]

    def test_the_markdown_table_prints_the_sizes_and_files_of_the_rows_the_rest_and_the_total(self) -> None:
        lines = markdown_table(self.rows, "Linux x86_64").splitlines()
        self.assertEqual(lines[0], "### Agent runtime sizes on Linux x86_64")
        self.assertEqual(lines[4], "| 30.00 | 2 | p00 |")
        self.assertEqual(lines[4 + SHOWN - 1], "| 11.00 | 2 | p19 |")
        self.assertEqual(lines[4 + SHOWN], "| 40.00 | 10 | 5 more rows |")
        self.assertEqual(lines[5 + SHOWN], "| **450.00** | **50** | **total** |")

    def test_the_text_table_prints_the_sizes_and_files_of_the_rows_the_rest_and_the_total(self) -> None:
        body = [line.split(maxsplit=2) for line in text_table(self.rows).splitlines()[1:]]
        self.assertEqual(body[0], ["30.00", "2", "p00"])
        self.assertEqual(body[SHOWN - 1], ["11.00", "2", "p19"])
        self.assertEqual(body[SHOWN], ["40.00", "10", "5 more rows"])
        self.assertEqual(body[SHOWN + 1], ["450.00", "50", "total"])


class Summary(FakeRuntime):
    windows = True

    def test_each_call_appends_one_table_and_keeps_what_the_file_held(self) -> None:
        rows = measure(self.layout)
        table = markdown_table(rows, "Linux x86_64")
        summary = self.base / "summary.md"
        kept = "# Earlier step\n\nkept line\n"
        summary.write_text(kept, encoding="utf-8")
        append_markdown(rows, summary, "Linux x86_64")
        self.assertEqual(summary.read_text(encoding="utf-8"), kept + table)
        append_markdown(rows, summary, "Linux x86_64")
        self.assertEqual(summary.read_text(encoding="utf-8"), kept + table + table)


class SystemName(unittest.TestCase):
    def test_darwin_is_called_macos(self) -> None:
        self.assertEqual(system_name("Darwin"), "macOS")

    def test_other_systems_keep_their_name(self) -> None:
        self.assertEqual(system_name("Windows"), "Windows")
        self.assertEqual(system_name("Linux"), "Linux")


class Main(FakeRuntime):
    """main() in process on a fake macOS runtime, as a build runs it with --summary."""

    windows = False

    def test_main_prints_the_text_table_and_appends_the_markdown_to_the_summary(self) -> None:
        self.add({f"{SP_POSIX}/torch/lib/libtorch.dylib": 3 * MIB})
        rows = measure(self.layout)
        summary = self.base / "summary.md"
        kept = "# Earlier step\n\nkept line\n"
        summary.write_text(kept, encoding="utf-8")
        stdout = io.StringIO()
        argv = ["runtime_sizes.py", str(self.root), "--summary", str(summary)]
        with (
            mock.patch("runtime_sizes.own_layout", return_value=self.layout),
            mock.patch.object(sys, "prefix", sys.base_prefix),
            mock.patch.object(sys, "argv", argv),
            mock.patch("platform.system", return_value="Darwin"),
            mock.patch("platform.machine", return_value="arm64"),
            contextlib.redirect_stdout(stdout),
        ):
            main()
        self.assertEqual(stdout.getvalue(), text_table(rows))
        written = summary.read_text(encoding="utf-8")
        self.assertEqual(written, kept + markdown_table(rows, "macOS arm64"))
        lines = written.removeprefix(kept).splitlines()
        self.assertEqual(lines[0], "### Agent runtime sizes on macOS arm64")
        self.assertIn("| 3.00 | 1 | torch |", lines)


class PosixLayout(FakeRuntime):
    windows = False

    def test_lib_outside_the_standard_library_is_its_own_row(self) -> None:
        rows = by_name(measure(self.layout))
        self.assertEqual(rows[STDLIB], Row(STDLIB, 900, 2))
        self.assertEqual(rows["lib/"], Row("lib/", 400, 1))
        self.assertEqual(rows["bin/"], Row("bin/", 3000, 1))
        self.assertEqual(rows["share/"], Row("share/", 30, 1))
        self.assertEqual(rows["pandas"], Row("pandas", 2000, 1))
        self.assertNotIn(ROOT_FILES, rows)

    def test_a_link_to_a_folder_is_counted_as_a_link_and_not_walked_into(self) -> None:
        outside = self.base / "outside"
        write_sized(outside, {"big.bin": 50_000})
        self.link(self.sp / "pandas/vendor", outside)
        self.link(self.root / "bin/python3", self.root / "bin/python3.12")
        rows = by_name(measure(self.layout))
        self.assertEqual(rows["pandas"].files, 2)
        self.assertLess(rows["pandas"].size, 2000 + 50_000)
        self.assertEqual(rows["bin/"].files, 2)
        self.assertLess(rows["bin/"].size, 2 * 3000)


class Script(unittest.TestCase):
    """The script's refusals, run as the build runs it; both end before anything is measured."""

    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="runtime-sizes-script-"))
        self.addCleanup(shutil.rmtree, self.base, True)

    def run_script(self, python: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(python), "-B", "-s", str(SCRIPT), *args], capture_output=True, text=True, encoding="utf-8"
        )

    def test_a_root_that_is_not_its_own_runtime_is_refused(self) -> None:
        result = self.run_script(BASE_PYTHON, str(self.base))
        self.assertEqual(result.returncode, 1)
        self.assertIn("Run this with the python of", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_a_virtual_environment_is_refused_without_a_traceback(self) -> None:
        if importlib.util.find_spec("venv") is None:
            self.skipTest("this python has no venv module (a pruned runtime)")
        venv = self.base / "venv"
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
        python = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        result = self.run_script(python, str(venv))
        self.assertEqual(result.returncode, 1)
        self.assertIn("is a virtual environment, not a bundled runtime", result.stderr)
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
