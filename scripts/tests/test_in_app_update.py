"""qa/update/in_app.py tells an app that updates itself from ones that get it wrong. Stand-in apps: nothing installs."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[2] / "qa" / "update" / "in_app.py"
SPEC = importlib.util.spec_from_file_location("in_app", SCRIPT)
in_app = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(in_app)

# `right` replaces itself as openSkydive does; each other word is one mistake. A running release leaves a file.
APP = '''#!{python}
import json, os, subprocess, sys, time, urllib.request
from pathlib import Path
here, how = Path({folder!r}), {how!r}
agent, runs = here / "agent", here / "runs"
if "--mcp" in sys.argv:
    agent.write_text("")
    if how != "agent ends":
        sys.stdin.read()
        agent.unlink()
    sys.exit()
if agent.exists() and how != "ignores the agent":
    if how != "silent":
        print("Something still uses openSkydive's files. Close it.", flush=True)
    time.sleep(10)
listed = json.load(urllib.request.urlopen(os.environ["OPENSKYDIVE_TEST_UPDATE"]))
files = urllib.request.urlopen(listed["platforms"]["any"]["url"]).read().decode().split("|")
if files[1].endswith("!") and how != "accepts tampering":
    print("The signature verification failed", flush=True)
    time.sleep(10)
if how == "loses settings":
    (Path(os.environ["OPENSKYDIVE_HOME"]) / "settings.json").write_text("{{}}")
if how == "does nothing":
    time.sleep(10)
if how != "forgets a file":
    (here / "other").write_text(files[1])
if how != "does not open":
    runs.write_text("")
if agent.exists():
    print("Something still uses openSkydive's files", flush=True)
(here / "app").write_text(files[0])
if how == "closes again":
    subprocess.Popen(["/bin/sh", "-c", 'sleep 0.7; rm "$0"', str(runs)])
if how == "stays open":
    time.sleep(10)
'''


@unittest.skipIf(os.name == "nt", "the stand-in apps are scripts with a #! line")
class InAppUpdate(unittest.TestCase):
    def update(self, how: str) -> tuple[str | None, str]:
        """Why the check failed, or None, and what it printed."""
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name).resolve()
            release = folder / "release"
            release.mkdir()
            (release / "file").write_text("new app|new other")
            address = f"{in_app.RELEASES}v0.4.0/file"
            (release / "latest.json").write_text(json.dumps({"version": "0.4.0", "platforms": {"any": {"url": address}}}))
            paths = {part: folder / part for part in ("app", "new-app", "other", "new-other")}
            for part, text in {"new-app": "new app", "other": "old other", "new-other": "new other"}.items():
                paths[part].write_text(text)
            paths["app"].write_text(APP.format(python=sys.executable, folder=str(folder), how=how))
            if how == "installed already":
                paths["other"].write_text("new other")
            paths["app"].chmod(0o755)
            said = io.StringIO()
            arguments = [paths["app"], release, paths["new-app"], paths["other"], paths["new-other"]]
            running = mock.patch.object(in_app, "ids", lambda app: {1} if (folder / "runs").exists() else set())
            limits = mock.patch.multiple(in_app, SETTLES_S=1, UPDATES_S=2)
            # Failed checks can leave a stand-in waiting on stdin or sleeping. Reap it before deleting its files.
            spawn = subprocess.Popen
            with contextlib.ExitStack() as children, contextlib.redirect_stdout(said), running, limits:
                def tracked(*args, **kwargs):
                    child = children.enter_context(spawn(*args, **kwargs))
                    children.callback(child.kill)
                    return child

                children.enter_context(mock.patch.object(in_app.subprocess, "Popen", tracked))
                try:
                    in_app.main([str(argument) for argument in arguments])
                except SystemExit as failed:
                    return str(failed.code), said.getvalue()
            return None, said.getvalue()

    def test_an_app_that_updates_itself_passes(self) -> None:
        why, said = self.update("right")
        self.assertIsNone(why)
        self.assertEqual(len(said.splitlines()), 6)
        self.assertIn("The tampered update was rejected", said)
        self.assertIn("The app updated itself and runs again.", said)

    def test_each_mistake_is_found(self) -> None:
        for how, expected in {
            "installed already": "is the release's already",
            "accepts tampering": "The tampered update was rejected",
            "loses settings": "settings were lost",
            "silent": "With another agent's session open",
            "ignores the agent": "the app was replaced, or the agent's session ended",
            "agent ends": "the app was replaced, or the agent's session ended",
            "does nothing": "The files are the release's: not in 2 s",
            "forgets a file": "The files are the release's: not in 2 s",
            "stays open": "The app that installed it ended: not in 2 s",
            "does not open": "The release was started: not in 2 s",
            "closes again": "the release did not keep running",
        }.items():
            with self.subTest(how):
                why, _ = self.update(how)
                self.assertIsNotNone(why)
                self.assertIn(expected, why)

    def test_the_apps_own_program_is_found_by_its_path(self) -> None:
        with tempfile.TemporaryDirectory() as name:
            self.assertEqual(in_app.ids(Path(name) / "app"), set())
        program = subprocess.Popen(["/bin/cat"], stdin=subprocess.PIPE)
        self.assertIn(program.pid, in_app.ids(Path("/bin/cat")))
        program.communicate()


if __name__ == "__main__":
    unittest.main()
