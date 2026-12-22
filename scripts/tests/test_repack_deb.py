"""repack_deb.py on a small .deb whose links became copies, as Tauri writes it."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "repack_deb.py"
BRIDGE = Path("usr/lib/openSkydive/bridge")
CONTROL = "Package: open-skydive\nVersion: 1.0\nArchitecture: all\nMaintainer: t\nDepends: python3\nDescription: t\n"


@unittest.skipUnless(shutil.which("dpkg-deb"), "needs dpkg-deb")
class RepackDeb(unittest.TestCase):
    def setUp(self) -> None:
        self.base = Path(tempfile.mkdtemp(prefix="repack-deb-"))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.runtime = self.base / "runtime"
        (self.runtime / "bin").mkdir(parents=True)
        (self.runtime / "bin/python3.12").write_bytes(b"python" * 1000)
        (self.runtime / "bin/python3.12").chmod(0o755)
        (self.runtime / "bin/python3").symlink_to("python3.12")
        package = self.base / "package"
        # copytree follows links by default, so the package gets copies.
        shutil.copytree(self.runtime, package / BRIDGE / "runtime")
        (package / "DEBIAN").mkdir()
        (package / "DEBIAN/control").write_text(CONTROL)
        self.deb = self.base / "app.deb"
        self.run_tool("dpkg-deb", "-Zgzip", "--root-owner-group", "-b", str(package), str(self.deb))

    def run_tool(self, *command: str) -> str:
        return subprocess.run(command, check=True, capture_output=True, text=True).stdout

    def repack(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["python3", str(SCRIPT), str(self.deb), str(self.runtime)], capture_output=True, text=True)

    def unpacked(self) -> Path:
        out = self.base / "out"
        self.run_tool("dpkg-deb", "-R", str(self.deb), str(out))
        return out

    def test_links_come_back_and_files_keep_their_content_and_mode(self) -> None:
        self.assertEqual(self.repack().returncode, 0)
        bin_dir = self.unpacked() / BRIDGE / "runtime/bin"
        self.assertEqual((bin_dir / "python3").readlink(), Path("python3.12"))
        self.assertEqual((bin_dir / "python3.12").read_bytes(), b"python" * 1000)
        self.assertEqual((bin_dir / "python3.12").stat().st_mode & 0o777, 0o755)

    def test_the_package_is_xz_and_owned_by_root_with_its_control_fields(self) -> None:
        self.assertEqual(self.repack().returncode, 0)
        self.assertIn("data.tar.xz", self.run_tool("ar", "t", str(self.deb)))
        self.assertEqual(self.run_tool("dpkg-deb", "-f", str(self.deb), "Depends").strip(), "python3")
        listing = self.run_tool("dpkg-deb", "-c", str(self.deb)).splitlines()
        self.assertTrue(all(" root/root " in line for line in listing), listing)

    def test_the_checksums_and_installed_size_describe_the_new_content(self) -> None:
        self.assertEqual(self.repack().returncode, 0)
        out = self.unpacked()
        self.assertEqual(
            (out / "DEBIAN/md5sums").read_text().split()[1::2], [(BRIDGE / "runtime/bin/python3.12").as_posix()]
        )
        subprocess.run(["md5sum", "-c", "--quiet", "DEBIAN/md5sums"], cwd=out, check=True)
        self.assertEqual(self.run_tool("dpkg-deb", "-f", str(self.deb), "Installed-Size").strip(), "6")

    def test_a_copy_that_differs_from_the_links_target_stops_the_build(self) -> None:
        (self.runtime / "bin/python3").unlink()
        (self.runtime / "bin/python3").symlink_to("other")
        (self.runtime / "bin/other").write_bytes(b"other")
        before = self.deb.read_bytes()
        result = self.repack()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("bin/python3", result.stderr)
        self.assertEqual(self.deb.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
