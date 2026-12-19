"""assemble.sh keeps merged-/usr directory links when it extracts a package (regression: dbus ships ./lib/)."""
import io
import re
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent


def package_tree():
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name in ("./lib/", "./lib/systemd/", "./lib/systemd/system/"):
            info = tarfile.TarInfo(name)
            info.type, info.mode = tarfile.DIRTYPE, 0o755
            tar.addfile(info)
        info = tarfile.TarInfo("./lib/systemd/system/example.service")
        info.size = 2
        tar.addfile(info, io.BytesIO(b"x\n"))
    return buffer.getvalue()


class MergedUsrExtraction(unittest.TestCase):
    def test_recipe_extracts_through_directory_links(self):
        line = re.search(r'dpkg-deb --fsys-tarfile "\$deb" \| (tar -x -C / [^\n]*)', (HERE / "assemble.sh").read_text())
        self.assertIsNotNone(line, "assemble.sh must stream the package through tar")
        self.assertNotIn('dpkg-deb -x "$deb" /', (HERE / "assemble.sh").read_text())
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "usr/lib/x86_64-linux-gnu").mkdir(parents=True)
            (root / "usr/lib/x86_64-linux-gnu/loader").write_text("kept")
            (root / "lib").symlink_to("usr/lib")
            command = line.group(1).replace("-C /", f"-C {root}", 1).split() + ["--no-same-owner"]
            subprocess.run(command, input=package_tree(), check=True)
            self.assertTrue((root / "lib").is_symlink())
            self.assertEqual((root / "lib/x86_64-linux-gnu/loader").read_text(), "kept")
            self.assertTrue((root / "usr/lib/systemd/system/example.service").is_file())


class ExtractCheckInterpreter(unittest.TestCase):
    """The strict extract-check needs Jammy's own python3, which a recorded base image lacks: the kit carries it."""

    def test_kit_captures_jammy_python_and_assemble_fails_closed_without_it(self):
        capture, assemble = ((HERE / name).read_text() for name in ("capture.sh", "assemble.sh"))
        self.assertRegex(capture, r"check_debs=\(python3\)")
        self.assertIn('install \\\n    "${runtime_debs[@]}" "${check_debs[@]}"', capture)
        check = assemble.index('/usr/bin/python3 -I -B "$here/archive.py" extract-check')
        guard = assemble.index("sys.version_info[:2] == (3, 10)")
        self.assertLess(assemble.index('dpkg-deb --fsys-tarfile "$deb"'), guard)
        self.assertLess(guard, check)


class NoBytecodeInPack(unittest.TestCase):
    """The pack carries no bytecode: assemble.sh removes every __pycache__ after the last import and before tar; the
    keeper starts the server with -B and PYTHONDONTWRITEBYTECODE=1, so nothing writes into the SDK trees; -I
    descendants (the native driver) may still write stdlib bytecode.
    Recommended: unpack the bundle read-only, which enforces the stated no-writer assumption. To check an archive:
        tar -tzf openskydive-guest.tar.gz | grep -E '(^|/)__pycache__(/|$)|[.]pyc$'      # must print nothing
    """

    def test_assemble_removes_pycache_after_the_last_import_and_before_tar(self):
        text = (HERE / "assemble.sh").read_text()
        removal = text.index("find runtime -type d -name __pycache__ -prune -exec rm -rf -- {} +")
        validate = text.index('"$py" -I -B "$here/archive.py" validate runtime')
        pack = text.index("tar --format=gnu --sort=name")
        self.assertLess(text.index('"$py" -I "$here/verify.py"'), removal)       # last import step before it
        self.assertLess(removal, validate)
        self.assertLess(validate, pack)
        between = text[removal:pack].splitlines()[1:]
        self.assertTrue(all('"$py"' not in line or " -B " in line for line in between), between)

    def test_the_removal_line_leaves_no_bytecode(self):
        line = "find runtime -type d -name __pycache__ -prune -exec rm -rf -- {} +"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for rel in ("runtime/lib/site/pkg/__pycache__/m.cpython-312.pyc",
                        "runtime/lib/site/pkg/sub/__pycache__/n.cpython-312.opt-1.pyc",
                        "runtime/lib/site/pkg/__pycache__/nested/__pycache__/x.pyc", "runtime/lib/site/pkg/m.py"):
                (root / rel).parent.mkdir(parents=True, exist_ok=True)
                (root / rel).write_bytes(b"x")
            subprocess.run(line, shell=True, cwd=root, check=True)
            left = [str(p.relative_to(root)) for p in root.rglob("*")
                    if p.name == "__pycache__" or p.suffix == ".pyc"]
            self.assertEqual(left, [])
            self.assertTrue((root / "runtime/lib/site/pkg/m.py").is_file())


if __name__ == "__main__":
    unittest.main()
