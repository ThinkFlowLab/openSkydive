"""Standard placement from this checkout only: no runner, no private glue. Local files only."""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parents[1]
sys.path[:0] = [str(TESTS), str(ROOT / "host"), str(ROOT / "standard")]
from fake_pack import make_pack  # noqa: E402
from place import place, read_key  # noqa: E402
import place_standard  # noqa: E402
from place_standard import content_files, content_version, definition_content, standard_place  # noqa: E402
import std_common  # noqa: E402

VERSION = re.compile(r"messages-v1-c[0-9a-f]{12}")
SUPPORTED = re.compile(r"messages-v1-support1-c[0-9a-f]{12}")


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def support_tar():
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for name, data in (("lib/libexample.so.1", b"\x7fELF"), ("typelib/Example-1.0.typelib", b"GOBJ"),
                           ("LICENSES/example", b"license text")):
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o644
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


class StandardPlacement(unittest.TestCase):
    def setUp(self):
        context = tempfile.TemporaryDirectory()
        self.addCleanup(context.cleanup)
        self.root = Path(context.name)
        self.pack = make_pack(self.root)
        self.key = self.root / "private" / "gate.key"
        self.key.parent.mkdir()
        self.key.write_bytes(os.urandom(32))
        self.key.chmod(0o400)

    def test_layout_uses_only_this_checkout(self):
        entry = standard_place(self.root / "catalogue", self.pack, "127.0.0.1", self.key)
        placed = entry.parent
        definition = json.loads(entry.read_text())
        (version,) = definition["versions"]
        self.assertRegex(version, VERSION)
        self.assertEqual(definition["default"], version)
        for name in ("keeper.py", "port_client.py", "desktop_code.py"):
            self.assertEqual(sha(placed / "common" / name), sha(ROOT / "transport" / name))
        self.assertEqual(sorted(p.name for p in (placed / "common").iterdir()),
                         ["desktop_code.py", "keeper.py", "port_client.py"])
        for name in ("acp_agent.py", "portable_session.py", "std_bridge.py", "std_common.py", "std_standin.py"):
            self.assertEqual(sha(placed / "standard" / name), sha(ROOT / "standard" / name))
        for name in ("port_client.py", "desktop_code.py"):
            self.assertEqual(sha(placed / "standard" / name), sha(ROOT / "transport" / name))
        # stock/ holds only what the standard runtime pins or dispatch.py checks: the pack reader and the route table.
        self.assertEqual(sorted(p.name for p in (placed / "stock").iterdir()), ["model_routes.py", "pack.py", "release.json"])
        self.assertEqual(sha(placed / "stock" / "pack.py"), sha(ROOT / "host" / "pack.py"))
        index = json.loads((placed / "participant.json").read_text())
        self.assertNotIn("reference", index)
        self.assertNotIn("reference", json.loads((placed / "stock" / "release.json").read_text()))
        self.assertEqual(definition["versions"][version]["start"]["acp"][-1], sha(placed / "participant.json"))
        # Recomputable from the two placed files alone: participant.json and agent.json.
        self.assertEqual(version, content_version(index["pack_sha256"], None, index["files"], definition_content(definition)))
        pins = std_common.read_pins(str(placed / "pins.json"))
        self.assertEqual(pins["glue"]["dir"], str(placed / "common"))

    def test_support_archive_is_pinned_and_checked(self):
        data = support_tar()
        archive = self.root / "support.tar"
        archive.write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        with self.assertRaises(ValueError):
            standard_place(self.root / "wrong", self.pack, "127.0.0.1", self.key, archive, "0" * 64)
        self.assertFalse((self.root / "wrong" / "agents" / "openskydive-osworld1").exists())
        entry = standard_place(self.root / "catalogue", self.pack, "127.0.0.1", self.key, archive, digest)
        placed = entry.parent
        definition = json.loads(entry.read_text())
        (version,) = definition["versions"]  # one version for every route
        self.assertRegex(version, SUPPORTED)
        self.assertEqual(definition["versions"][version]["env"]["OSD_ROUTE"], "{opt_route}")
        self.assertEqual(definition["options"]["route"]["values"], ["haiku-direct", "ember-openrouter"])
        self.assertEqual(sha(placed / "support" / "support.tar"), digest)
        self.assertEqual(json.loads((placed / "pins.json").read_text())["support"], {"dir": "support", "sha256": digest})

    def test_documented_cli_runs_isolated(self):
        """The README's exact invocation: `python3 -I host/place_standard.py ...` from benchmarks/osworld1."""
        data = support_tar()
        archive = self.root / "support.tar"
        archive.write_bytes(data)
        command = [sys.executable, "-I", "host/place_standard.py", "--catalogue", str(self.root / "cli"),
                   "--pack", str(self.pack), "--interface", "127.0.0.1", "--gate-key-file", str(self.key),
                   "--standard-support", str(archive), "--standard-support-sha256", hashlib.sha256(data).hexdigest()]
        done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=120, env={"PATH": "/usr/bin:/bin"})
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        entry = Path(done.stdout.strip())
        (version,) = json.loads(entry.read_text())["versions"]
        self.assertRegex(version, SUPPORTED)

    def test_private_attestation_file(self):
        """read_key (host/place.py), still on the placement path: a private 0400, single-link, 32-byte regular file
        reached without a symbolic link, whose bytes never reach the placed files."""
        key = self.root / "host-private.key"
        key.write_bytes(os.urandom(32))
        key.chmod(0o400)
        secret = read_key(key, os.getuid())
        link = self.root / "linked.key"
        link.symlink_to(key)
        with self.assertRaises(OSError):
            read_key(link, os.getuid())
        key.chmod(0o440)
        with self.assertRaises(ValueError):
            read_key(key, os.getuid())
        key.chmod(0o400)
        entry = standard_place(self.root / "catalogue", self.pack, "127.0.0.1", key)
        placed = "".join(p.read_text(errors="replace") for p in entry.parent.rglob("*") if p.is_file() and
                         p.suffix in (".json", ".py"))
        self.assertNotIn(secret.hex(), placed)
        os.link(key, self.root / "second.key")
        with self.assertRaises(ValueError):
            read_key(key, os.getuid())

    def test_placed_participant_resolves_its_pins(self):
        """The standard participant reads the placed pins.json through std_common.read_pins, so the
        placement's relative folders resolve and the keeper, pack and support are readable before any port call."""
        data = support_tar()
        archive = self.root / "support.tar"
        archive.write_bytes(data)
        entry = standard_place(self.root / "catalogue", self.pack, "127.0.0.1", self.key, archive,
                               hashlib.sha256(data).hexdigest())
        placed = entry.parent / "standard"
        probe = r"""
import json, os, sys
sys.path.insert(0, sys.argv[1])
import acp_agent, std_common
env = {"OSD_KEY": "nullius-relay", "OSD_API": "messages", "OSD_MODEL": "claude-haiku-5-5", "OSD_PROFILE": "raw", "OSD_AGENT": "classic", "OSD_ROUTE": "haiku-direct",
       "OSD_BASE_URL": "http://relay:8080/u0001/v1", "HOME": sys.argv[2], "OSD_PINS": sys.argv[3]}
import model_routes
settings, pins, _ = acp_agent.load_settings(env, std_common.relay_target, model_routes, std_common.read_pins)
keeper = std_common.pinned_bytes(pins, "glue", "keeper.py")
data, name, digest = std_common.pack_archive(pins)
print(json.dumps({"glue_abs": os.path.isabs(pins["glue"]["dir"]), "keeper": len(keeper) > 0, "pack": len(data) > 0}))
"""
        home = self.root / "home"
        home.mkdir(mode=0o700)
        done = subprocess.run([sys.executable, "-I", "-c", probe, str(placed), str(home), str(entry.parent / "pins.json")],
                              cwd=self.root, capture_output=True, text=True, timeout=120, env={"PATH": "/usr/bin:/bin"})
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        self.assertEqual(json.loads(done.stdout), {"glue_abs": True, "keeper": True, "pack": True})

    def test_upstream_tested_is_the_pack_commit(self):
        """upstream.tested names the commit the pack was built from, in the placed entry and in place()'s own."""
        other = self.root / "pack2"
        shutil.copytree(self.pack, other)
        changed = json.loads((self.pack / "manifest.json").read_text())
        changed["openskydive_commit"] = "1" * 40
        (other / "manifest.json").write_text(json.dumps(changed))
        self.assertNotIn("tested", json.loads((ROOT / "host" / "agent.json").read_text())["upstream"])
        for pack, commit in ((self.pack, "0" * 40), (other, "1" * 40)):
            with self.subTest(commit=commit[:1]):
                entry = standard_place(self.root / f"catalogue-{commit[:1]}", pack, "127.0.0.1", self.key)
                definition = json.loads(entry.read_text())
                self.assertEqual(definition["upstream"]["tested"], commit)
                self.assertEqual(definition["upstream"]["repository"], "https://github.com/ThinkFlowLab/openSkydive")
                stock = place(self.root / f"stock-{commit[:1]}", pack, "127.0.0.1", self.key)
                self.assertEqual(json.loads(stock.read_text())["upstream"]["tested"], commit)

    def test_app_commit_is_the_pack_commit(self):
        """participant.json's app is the pack manifest's openskydive_commit; --app-commit refuses any other pack."""
        commit = json.loads((self.pack / "manifest.json").read_text())["openskydive_commit"]
        for wrong in ("1" * 40, "0" * 39, "0" * 40 + "\n", "A" * 40):
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                standard_place(self.root / "wrong", self.pack, "127.0.0.1", self.key, app_commit=wrong)
        self.assertFalse((self.root / "wrong").exists())
        entry = standard_place(self.root / "catalogue", self.pack, "127.0.0.1", self.key, app_commit=commit)
        self.assertEqual(json.loads((entry.parent / "participant.json").read_text())["app"], commit)
        command = [sys.executable, "-I", "host/place_standard.py", "--catalogue", str(self.root / "cli"), "--pack",
                   str(self.pack), "--interface", "127.0.0.1", "--gate-key-file", str(self.key), "--app-commit", "1" * 40]
        done = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, timeout=120, env={"PATH": "/usr/bin:/bin"})
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("another openSkydive commit", done.stderr)
        self.assertFalse((self.root / "cli" / "agents" / "openskydive-osworld1").exists())

    def test_fresh_catalogue_required(self):
        standard_place(self.root / "catalogue", self.pack, "127.0.0.1", self.key)
        with self.assertRaises(ValueError):
            standard_place(self.root / "catalogue", self.pack, "127.0.0.1", self.key)


class ContentVersion(unittest.TestCase):
    """The version name is derived from what was placed: the pack, the support archive and this checkout's files."""

    def setUp(self):
        context = tempfile.TemporaryDirectory()
        self.addCleanup(context.cleanup)
        self.root = Path(context.name)
        self.pack = make_pack(self.root)
        self.keys = 0

    def key(self):
        self.keys += 1
        key = self.root / f"private{self.keys}" / "gate.key"
        key.parent.mkdir()
        key.write_bytes(os.urandom(32))
        key.chmod(0o400)
        return key

    def version(self, pack=None, interface="127.0.0.1", support=None):
        self.keys += 1
        args = (self.root / f"catalogue{self.keys}", pack or self.pack, interface, self.key())
        if support is not None:
            archive = self.root / f"support{self.keys}.tar"
            archive.write_bytes(support)
            args += (archive, hashlib.sha256(support).hexdigest())
        entry = standard_place(*args)
        definition = json.loads(entry.read_text())
        (version,) = definition["versions"]
        self.assertEqual(definition["default"], version)
        return version, entry.parent

    ENTRY = {"schema": "nullius.agent/v1", "key": "openskydive-osworld1", "label": "openSkydive", "summary": "s",
             "upstream": {"repository": "https://example.invalid/x", "tested": "0" * 40},
             "options": {"route": {"values": ["a", "b"], "default": "a"}}, "env": {"OSD_ROUTE": "{opt_route}"},
             "default": "messages-v1-c000000000000",
             "versions": {"messages-v1-c000000000000": {"model": {"env": {"OSD_MODEL": "{model}"}},
                                                        "install": {"python": "3.10"}, "env": {"OSD_ROUTE": "{opt_route}"},
                                                        "start": {"acp": ["/usr/bin/python3", "{here}/d.py", "f" * 64]}}}}

    def test_scheme_is_the_documented_canonical_json(self):
        files = {"standard/std_common.py": "b" * 64, "dispatch.py": "c" * 64, "stock/release.json": "d" * 64,
                 "support/support.tar": "e" * 64}
        definition = definition_content(self.ENTRY)
        block = dict(self.ENTRY["versions"]["messages-v1-c000000000000"], start={"acp": ["/usr/bin/python3", "{here}/d.py"]})
        self.assertEqual(definition, {**{k: v for k, v in self.ENTRY.items() if k not in ("default", "versions")},
                                      "version": block})
        content = {"scheme": 2, "pack_manifest_sha256": "a" * 64, "support_sha256": None,
                   "files": {"dispatch.py": "c" * 64, "standard/std_common.py": "b" * 64}, "definition": definition}
        tag = hashlib.sha256(json.dumps(content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:12]
        self.assertEqual(content_version("a" * 64, None, files, definition), "messages-v1-c" + tag)
        self.assertEqual(content_version("a" * 64, None, dict(reversed(files.items())), definition), "messages-v1-c" + tag)
        supported = content_version("a" * 64, "f" * 64, files, definition)
        self.assertRegex(supported, SUPPORTED)
        self.assertNotEqual(supported[-12:], tag)

    def test_the_definition_is_in_the_tag_but_not_its_own_name_or_digest(self):
        files = {"dispatch.py": "c" * 64}
        base = content_version("a" * 64, None, files, definition_content(self.ENTRY))

        def changed(edit):
            entry = json.loads(json.dumps(self.ENTRY))
            edit(entry, entry["versions"]["messages-v1-c000000000000"])
            return content_version("a" * 64, None, files, definition_content(entry))

        # Circular or host-specific: the version's own name, default and the start argv's participant.json digest.
        def rename(entry, block):
            entry["versions"] = {"messages-v1-cffffffffffff": block}
            entry["default"] = "messages-v1-cffffffffffff"
        self.assertEqual(changed(rename), base)
        self.assertEqual(changed(lambda e, b: b["start"]["acp"].__setitem__(-1, "0" * 64)), base)
        # Everything a run gets changes it.
        edits = {"options": lambda e, b: e["options"]["route"]["values"].append("c"),
                 "option default": lambda e, b: e["options"]["route"].__setitem__("default", "b"),
                 "env": lambda e, b: e["env"].__setitem__("OSD_EXTRA", "1"),
                 "version env": lambda e, b: b["env"].__setitem__("OSD_ROUTE", "{opt_other}"),
                 "model": lambda e, b: b["model"]["env"].__setitem__("OSD_MODEL", "fixed"),
                 "install": lambda e, b: b["install"].__setitem__("python", "3.11"),
                 "start": lambda e, b: b["start"]["acp"].insert(1, "-I"),
                 "key": lambda e, b: e.__setitem__("key", "other"),
                 "schema": lambda e, b: e.__setitem__("schema", "nullius.agent/v2"),
                 "upstream": lambda e, b: e["upstream"].__setitem__("tested", "1" * 40),
                 "label": lambda e, b: e.__setitem__("label", "other")}
        for name, edit in edits.items():
            with self.subTest(name):
                self.assertNotEqual(changed(edit), base)

    def test_an_unknown_placed_file_is_refused(self):
        for path in ("participant.json", "agent.json", "extra.py", "standard/sub/x.py", "support/other.tar", "pack/x"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                content_files({path: "0" * 64})

    def test_same_inputs_give_the_same_version(self):
        first, placed = self.version()
        self.assertEqual(self.version()[0], first)
        self.assertEqual(self.version(interface="10.0.0.1")[0], first)  # another interface and another key
        index = json.loads((placed / "participant.json").read_text())
        self.assertNotEqual(sha(placed / "stock" / "release.json"), sha(self.version()[1] / "stock" / "release.json"))
        self.assertIn("stock/release.json", index["files"])  # host-specific: in the index, not in the version

    def test_pack_and_support_change_the_version(self):
        plain = self.version()[0]
        manifest_path = self.pack / "manifest.json"
        other = self.root / "pack2"
        shutil.copytree(self.pack, other)
        changed = json.loads(manifest_path.read_text())
        changed["openskydive_commit"] = "1" * 40
        (other / "manifest.json").write_text(json.dumps(changed))
        self.assertNotEqual(self.version(pack=other)[0], plain)
        with_support = self.version(support=support_tar())[0]
        self.assertRegex(with_support, SUPPORTED)
        buffer = io.BytesIO(support_tar())
        with tarfile.open(fileobj=buffer, mode="a") as tar:
            info = tarfile.TarInfo("share/extra")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
        self.assertNotEqual(self.version(support=buffer.getvalue())[0], with_support)

    def test_a_changed_option_or_env_changes_the_version(self):
        plain = self.version()[0]
        options = json.loads(json.dumps(place_standard.OPTIONS))
        options["profile"]["values"].append("assisted-v3")
        with mock.patch.object(place_standard, "OPTIONS", options):
            self.assertNotEqual(self.version()[0], plain)
        with mock.patch.object(place_standard, "OPTION_ENV", {**place_standard.OPTION_ENV, "OSD_EXTRA": "1"}):
            changed, placed = self.version()
            self.assertNotEqual(changed, plain)
            self.assertEqual(json.loads((placed / "agent.json").read_text())["env"]["OSD_EXTRA"], "1")
        self.assertEqual(self.version(interface="10.0.0.1")[0], plain)  # another key and interface: unchanged

    def test_a_changed_checkout_file_changes_the_version(self):
        plain = self.version()[0]
        copy = self.root / "checkout"
        for part in ("host", "standard", "transport"):
            shutil.copytree(ROOT / part, copy / part, ignore=shutil.ignore_patterns("__pycache__", "tests"))
        shutil.copyfile(ROOT / "model_routes.py", copy / "model_routes.py")
        with mock.patch.object(place_standard, "HERE", copy / "host"), \
                mock.patch.object(place_standard, "TRANSPORT", copy / "transport"):
            self.assertEqual(self.version()[0], plain)  # the copy alone changes nothing
            for changed in ("standard/std_common.py", "standard/acp_agent.py", "host/dispatch.py", "model_routes.py",
                            "transport/keeper.py"):
                with self.subTest(changed=changed):
                    path = copy / changed
                    original = path.read_bytes()
                    path.write_bytes(original + b"\n# changed\n")
                    try:
                        self.assertNotEqual(self.version()[0], plain)
                    finally:
                        path.write_bytes(original)


if __name__ == "__main__":
    unittest.main()
