"""Isolated regression for terminfo alias materialization and extract-check."""
import importlib.util
import tarfile
import tempfile
import unittest
from pathlib import Path


def load(name):
    spec = importlib.util.spec_from_file_location(f"osworld1_build_{name}", str(Path(__file__).with_name(f"{name}.py")))
    spec.loader.exec_module(module := importlib.util.module_from_spec(spec))
    return module


normalize, archive = load("normalize"), load("archive")


class TerminfoAliases(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name).resolve()
        (self.tmp / "secret").write_bytes(b"keep")

    def tree(self, name, links):
        info = self.tmp / name / "share/terminfo"
        (info / "x").mkdir(parents=True)
        (info / "x/xterm").write_bytes(b"compiled")
        (info / "x/xterm").chmod(0o640)
        for alias, target in links.items():
            (info / alias).parent.mkdir(parents=True, exist_ok=True)
            (info / alias).symlink_to(target)
        return self.tmp / name, info

    def pack(self, root, name, uid=0):
        with tarfile.open(self.tmp / name, "w:gz") as tar:
            tar.add(root, "runtime", filter=lambda m: m.replace(uid=uid, gid=uid, uname="", gname="", deep=False))
        return self.tmp / name

    def test_nested_aliases_materialize_without_touching_sources(self):
        _, source = self.tree("source", {"X/alias": "../../../../runtime/share/terminfo/x/xterm"})
        root, info = self.tree("runtime", {"x/local": "xterm", "X/alias": "../x/xterm", "a/chain": "../X/alias",
                                           "n/deep/nested": "../../x/local", "s": str(source / "X")})
        before = (info / "x/xterm").stat()
        self.assertEqual(normalize.materialize_terminfo(root), 3)
        copies = [info / "X/alias", info / "a/chain", info / "n/deep/nested"]
        self.assertEqual([(p.is_symlink(), p.read_bytes(), p.stat().st_mode & 0o777) for p in copies],
                         [(False, b"compiled", 0o640)] * 3)
        after = (info / "x/xterm").stat()
        self.assertEqual((after.st_ino, after.st_mtime_ns), (before.st_ino, before.st_mtime_ns))
        self.assertTrue(all(p.is_symlink() for p in (info / "x/local", info / "s", source / "X/alias")))
        self.assertEqual(list(info.rglob(".*.materialized")), [])

    def test_invalid_aliases_abort_before_any_change(self):
        bad = {"outside": "../../../../secret", "dangling": "../x/missing", "directory": "../x", "loop": "../x/bad"}
        for case, target in bad.items():
            with self.subTest(case):
                root, info = self.tree(case, {"X/ok": "../x/xterm", "x/bad": target})
                self.assertRaises(ValueError, normalize.materialize_terminfo, root)
                self.assertTrue((info / "X/ok").is_symlink() and (info / "x/bad").is_symlink())
                self.assertEqual((self.tmp / "secret").read_bytes(), b"keep")

    def test_extract_check_is_strict_root_owned_and_private(self):
        root, info = self.tree("runtime", {"X/alias": "../x/xterm", "x/local": "xterm"})
        normalize.materialize_terminfo(root)
        self.assertRaisesRegex(ValueError, "root-owned", archive.extract_check, self.pack(root, "user.tgz", 1000))
        archive.extract_check(self.pack(root, "fixed.tgz"))
        (info / "x/abs").symlink_to("/etc/terminfo")  # the real strict data filter must still reject this
        self.assertRaises(tarfile.TarError, archive.extract_check, self.pack(root, "absolute.tgz"))
        self.assertEqual(list(self.tmp.glob(".extract-check-*")), [])
