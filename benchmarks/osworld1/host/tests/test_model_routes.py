"""Model routes: identity checks and one placement for every route. Local files only."""
import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parents[1]
sys.path[:0] = [str(TESTS), str(ROOT / "host"), str(ROOT / "transport"), str(ROOT)]
import model_routes  # noqa: E402

EMBER = model_routes.ROUTES["ember-openrouter"]
HAIKU = model_routes.ROUTES["haiku-direct"]


def identity(name=None, model="claude-haiku-5-5"):
    env = {"OSD_MODEL": model, "OSD_KEY": "nullius-relay", "OSD_API": "messages"}
    return env if name is None else {**env, "OSD_ROUTE": name}


class Identity(unittest.TestCase):
    def test_absent_route_is_the_original_direct_haiku(self):
        self.assertIs(model_routes.check_identity(identity()), HAIKU)

    def test_each_route_accepts_only_its_own_model(self):
        for name, selected in model_routes.ROUTES.items():
            self.assertIs(model_routes.check_identity(identity(name, selected.model)), selected)
            for other in model_routes.ROUTES.values():
                if other is not selected:
                    with self.assertRaises(ValueError):
                        model_routes.check_identity(identity(name, other.model))
        for env in (identity("ember-openrouter"), identity("haiku-direct", EMBER.model), identity(None, EMBER.model),
                    identity("openrouter-anything", EMBER.model), {**identity(), "OSD_KEY": "real"}):
            with self.assertRaises(ValueError):
                model_routes.check_identity(env)


def place_once(root):
    """One standard placement in a fresh catalogue under ``root``: (agent.json path, its definition)."""
    from fake_pack import make_pack
    from place_standard import standard_place
    pack = make_pack(root)
    key = root / "private" / "gate.key"
    key.parent.mkdir()
    key.write_bytes(os.urandom(32))
    key.chmod(0o400)
    entry = standard_place(root / "catalogue", pack, "127.0.0.1", key)
    return entry, json.loads(entry.read_text())


REFUSED = b"Invalid openSkydive participant placement or settings."


def dispatch(entry, env):
    """The placed dispatcher, run as the version's start command (stdin closed: the participant starts and stops)."""
    d = json.loads(entry.read_text())
    start = d["versions"][d["default"]]["start"]["acp"]
    run_env = {k: v for k, v in env.items() if v is not None}
    return subprocess.run([sys.executable, "-I", str(entry.parent / "dispatch.py"), start[-1]],
                          env=run_env, capture_output=True, timeout=60, stdin=subprocess.DEVNULL)


class Placement(unittest.TestCase):
    def test_one_version_serves_every_route(self):
        with tempfile.TemporaryDirectory() as folder:
            entry, d = place_once(Path(folder))
            (version,) = d["versions"]  # one content-derived version, no route suffix, whatever the route
            self.assertRegex(version, r"\Amessages-v1-c[0-9a-f]{12}\Z")
            options = {"OSD_TRANSPORT": "{opt_transport}", "OSD_PROFILE": "{opt_profile}", "OSD_AGENT": "{opt_agent}",
                       "OSD_ROUTE": "{opt_route}"}
            self.assertEqual(d["env"], options)
            self.assertEqual(d["versions"][version]["env"], options)  # replaces the shared env whole
            self.assertEqual({k: v for k, v in d["options"]["route"].items() if k != "summary"},
                             {"values": ["haiku-direct", "ember-openrouter"], "default": "haiku-direct"})
            self.assertEqual(d["options"]["route"]["default"], model_routes.DEFAULT_ROUTE)
            self.assertEqual(d["versions"][version]["model"]["env"]["OSD_MODEL"], "{model}")  # the run's --model
            routes = (ROOT / "model_routes.py").read_bytes()
            for placed in ("model_routes.py", "standard/model_routes.py", "stock/model_routes.py"):
                self.assertEqual((entry.parent / placed).read_bytes(), routes, placed)
            index = json.loads((entry.parent / "participant.json").read_text())
            self.assertEqual(index["routes"], list(model_routes.ROUTES))  # bound by the digest in the start argv
            self.assertNotIn("route", index)

    def test_placement_takes_no_route(self):
        from place_standard import standard_place
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(TypeError):
                standard_place(root / "c", root / "pack", "127.0.0.1", root / "key", route="ember-openrouter")
            done = subprocess.run([sys.executable, "-I", "host/place_standard.py", "--catalogue", str(root / "cli"),
                                   "--pack", str(root), "--interface", "127.0.0.1", "--gate-key-file", str(root / "k"),
                                   "--route", "ember-openrouter"], cwd=ROOT, capture_output=True, text=True,
                                  timeout=60, env={"PATH": "/usr/bin:/bin"})
            self.assertEqual(done.returncode, 2)
            self.assertIn("--route", done.stderr)
            self.assertFalse((root / "cli").exists())

    def test_dispatch_accepts_each_route_with_its_model_only(self):
        with tempfile.TemporaryDirectory() as folder:
            entry, _ = place_once(Path(folder))
            env = {"PATH": "/usr/bin:/bin", "OSD_TRANSPORT": "standard", "OSD_PROFILE": "raw", "OSD_AGENT": "classic", "OSD_API": "messages",
                   "OSD_KEY": "nullius-relay", "OSD_BASE_URL": "http://127.0.0.1:9/u/v1", "HOME": folder}
            for name, model in (("haiku-direct", HAIKU.model), ("ember-openrouter", EMBER.model)):
                passed = dispatch(entry, {**env, "OSD_ROUTE": name, "OSD_MODEL": model})
                self.assertNotIn(REFUSED, passed.stderr, name)  # positive controls
                self.assertEqual(passed.returncode, 0, (name, passed.stderr[-500:]))  # started cleanly
                # The removed stock transport is no longer a value: refused before anything starts.
                gone = dispatch(entry, {**env, "OSD_TRANSPORT": "stock", "OSD_ROUTE": name, "OSD_MODEL": model})
                self.assertEqual((gone.returncode, REFUSED in gone.stderr), (2, True), name)
                jiuwen = dispatch(entry, {**env, "OSD_AGENT": "jiuwen", "OSD_ROUTE": name, "OSD_MODEL": model})
                self.assertEqual((jiuwen.returncode, REFUSED in jiuwen.stderr), (0, False), name)
                # The agent is one of the two names, always given: no default, no other spelling.
                for agent in (None, "", "default", "Jiuwen", "v2"):
                    wrong = dispatch(entry, {**env, "OSD_AGENT": agent, "OSD_ROUTE": name, "OSD_MODEL": model})
                    self.assertEqual((wrong.returncode, REFUSED in wrong.stderr), (2, True), (name, agent))
            for changes in ({"OSD_ROUTE": "ember-openrouter", "OSD_MODEL": HAIKU.model},
                            {"OSD_ROUTE": "haiku-direct", "OSD_MODEL": EMBER.model},
                            {"OSD_ROUTE": "ember-openrouter", "OSD_MODEL": "meta/other"},
                            {"OSD_ROUTE": "openrouter-anything", "OSD_MODEL": EMBER.model},
                            {"OSD_ROUTE": "", "OSD_MODEL": HAIKU.model},
                            {"OSD_ROUTE": None, "OSD_MODEL": HAIKU.model},
                            {"OSD_ROUTE": "ember-openrouter", "OSD_MODEL": EMBER.model, "OSD_KEY": "real"}):
                done = dispatch(entry, {**env, **changes})
                self.assertEqual((done.returncode, REFUSED in done.stderr), (2, True), changes)

    def test_dispatch_refuses_a_changed_route_list(self):
        with tempfile.TemporaryDirectory() as folder:
            entry, _ = place_once(Path(folder))
            index = entry.parent / "participant.json"
            changed = json.loads(index.read_text())
            changed["routes"] = ["ember-openrouter"]
            index.chmod(0o600)
            index.write_text(json.dumps(changed, sort_keys=True) + "\n")
            env = {"PATH": "/usr/bin:/bin", "OSD_TRANSPORT": "standard", "OSD_PROFILE": "raw", "OSD_AGENT": "classic", "OSD_API": "messages",
                   "OSD_KEY": "nullius-relay", "OSD_BASE_URL": "http://127.0.0.1:9/u/v1", "HOME": folder,
                   "OSD_ROUTE": "ember-openrouter", "OSD_MODEL": EMBER.model}
            done = dispatch(entry, env)  # the start argv still pins the placed participant.json digest
            self.assertEqual((done.returncode, REFUSED in done.stderr), (2, True))


@unittest.skipUnless(os.environ.get("OSD_NULLIUS_APP"), "set OSD_NULLIUS_APP to a Nullius checkout's app/ folder")
class NulliusResolution(unittest.TestCase):
    """The placed definition through the own code of the Nullius checkout in OSD_NULLIUS_APP, imported read-only (no
    bytecode written)."""

    @classmethod
    def setUpClass(cls):
        sys.dont_write_bytecode = True  # never a __pycache__ in the Nullius checkout, even without -B
        if os.environ["OSD_NULLIUS_APP"] not in sys.path:
            sys.path.insert(0, os.environ["OSD_NULLIUS_APP"])
        home = tempfile.TemporaryDirectory()  # Nullius's own data and cache (definitions.save's lock) stay in here
        cls.addClassCleanup(home.cleanup)
        cls.addClassCleanup(lambda saved=os.environ.get("NULLIUS_HOME"): os.environ.pop("NULLIUS_HOME") if saved is None
                            else os.environ.__setitem__("NULLIUS_HOME", saved))
        os.environ["NULLIUS_HOME"] = home.name

    def test_every_route_resolves_with_both_options(self):
        from nullius.standard.contract import definitions
        from nullius.standard.requirements import install
        with tempfile.TemporaryDirectory() as folder:
            _, d = place_once(Path(folder))
            flat = definitions.resolve(d, d["default"])
            self.assertIsNotNone(flat)
            for name in model_routes.ROUTES:
                for transport, profile, agent in itertools.product(("standard",), ("raw", "assisted-v1", "assisted-v2"),
                                                                    ("jiuwen", "classic")):
                    given = {"transport": transport, "profile": profile, "agent": agent, "route": name}
                    values, bad = definitions.options_of(flat, given)
                    self.assertEqual(bad, [])
                    env = install.process_env(flat, "/install", "/home", values)
                    self.assertEqual({k: env.get(k) for k in ("OSD_TRANSPORT", "OSD_PROFILE", "OSD_AGENT", "OSD_ROUTE")},
                                     {"OSD_TRANSPORT": transport, "OSD_PROFILE": profile, "OSD_AGENT": agent,
                                      "OSD_ROUTE": name})
            self.assertNotEqual(definitions.options_of(flat, {"agent": "default"})[1], [])  # only the two names
            self.assertNotEqual(definitions.options_of(flat, {"transport": "stock"})[1], [])  # removed
            values, bad = definitions.options_of(flat, {})  # a run that sets nothing: the default route
            self.assertEqual((bad, values["route"]), ([], "haiku-direct"))
            self.assertNotEqual(definitions.options_of(flat, {"route": "openrouter-anything"})[1], [])

    def proof_fits_a_run_on_the_other_route(self, proved_on, run_on):
        """conform.check's record (standard/proofs/conform.py:181-189) for a proof on route ``proved_on``, saved with
        definitions.save and read back by definitions.get; then match.fit and a run on route ``run_on``.

        Whether this Nullius's fit gates on proofs is read from its behaviour on the unproven placement. A gating fit
        (Nullius before e20b6973, such as public 927fbb5b) refuses it until a proof on this version exists and
        refuses a proof on another version. A fit that does not gate (later Nullius, from e20b6973) fits it as
        placed, before and after the proof; the proof then only adds a record, under the same version."""
        from nullius.standard.contract import definitions, match, ports
        from nullius.standard.runner import run
        proof_route, run_route = model_routes.ROUTES[proved_on], model_routes.ROUTES[run_on]
        with tempfile.TemporaryDirectory() as folder:
            entry, placed = place_once(Path(folder))
            version = placed["default"]
            catalogue = str(entry.parents[2])
            ref = "openskydive-osworld1@" + version
            other = definitions.get("agent", ref, root=catalogue)  # loads with Nullius's own definition checks
            self.assertIsNotNone(other)
            bench = definitions.get("benchmark", "osworld1", root=definitions.CATALOGUE)  # the bundled one alone, read only
            port = "agent.computer/v1"
            self.assertEqual(bench["needs"], [port])
            kit = definitions.kit(port)
            unproven = match.fit(bench, other)
            gates = unproven != []  # a gating fit refuses the unproven placement; one that does not gate fits it
            self.assertEqual(str(other["upstream"]["version"]), version)
            # conform --model <the route's model> [--option route=...]: cli passes options(a.option), the given ones.
            given = {} if proved_on == model_routes.DEFAULT_ROUTE else {"route": proved_on}
            changed = {k: v for k, v in given.items() if v != ((other.get("options") or {}).get(k) or {}).get("default")}
            self.assertEqual(changed, given)  # the default route records no options; another records route=
            record = {"passed": 3, "ok": True, "model": proof_route.model,
                      "provider": "anthropic" if proved_on == "haiku-direct" else "custom",
                      "version": str((other.get("upstream") or {}).get("version") or ""),
                      "kit_version": definitions.kit_version(kit), "backend": "local", "job": "offline-fixture"}
            if changed:
                record["options"] = changed
            self.assertEqual(record["version"], version)
            got = {port: record}

            def change(cur):  # conform.check's own change(), verbatim in effect
                offers = [p for p in cur.get("offers") or [] if not (p in got and not got[p]["ok"])]
                offers += [p for p, r in got.items() if r["ok"] and p not in offers]
                proven = {p: r for p, r in (cur.get("proven") or {}).items()
                          if p in offers or not ports.known(p)}
                proven.update({p: {k: v for k, v in r.items() if k not in ("ok", "job")} for p, r in got.items() if r["ok"]})
                cur["offers"] = [p for p in ports.PORTS if p in offers]
                cur["proven"] = proven
            definitions.save(other, change)
            self.assertTrue((entry.parent / "proofs.json").is_file())
            proved = definitions.get("agent", ref, root=catalogue)
            self.assertEqual(proved["proven"][port]["model"], proof_route.model)
            self.assertEqual(proved["proven"][port].get("options"), changed or None)
            self.assertEqual(match.fit(bench, proved), [])  # on the version, not the model or options
            self.assertEqual(str(proved["upstream"]["version"]), version)  # the proof leaves the version as placed
            # The run on the other route, same version: its options are accepted, and its env passes dispatch.py.
            run_given = {} if run_on == model_routes.DEFAULT_ROUTE else {"route": run_on}
            values, bad = definitions.agent_options_of(bench, proved, run_given)
            self.assertEqual((bad, values["route"]), ([], run_on))
            home = Path(folder) / "home"
            home.mkdir(mode=0o700)

            def started(model):
                env = run.agent_env(proved, "/nonexistent-install", str(home), "http://127.0.0.1:9/u/v1", model, run_given)
                self.assertEqual((env["OSD_MODEL"], env["OSD_ROUTE"]), (model, run_on))
                return dispatch(entry, {**{k: v for k, v in env.items() if k.startswith("OSD_")},
                                        "PATH": "/usr/bin:/bin", "HOME": str(home)})
            done = started(run_route.model)
            self.assertNotIn(REFUSED, done.stderr)
            self.assertEqual(done.returncode, 0, done.stderr[-500:])
            done = started(proof_route.model)  # --model off the selected route: refused before the participant starts
            self.assertEqual((done.returncode, REFUSED in done.stderr), (2, True))
            # A proof recorded on another version (the old fixed name): a gating fit refuses it; one that does not
            # gate fits it, as it fit the unproven placement. This also keeps a gating Nullius from passing through
            # the second branch if the unproven placement ever fit there by mistake.
            stale = dict(proved, proven={port: dict(proved["proven"][port], version="messages-v1")})
            if gates:
                self.assertTrue(any("prove it again" in why for why in match.fit(bench, stale)))
            else:
                self.assertEqual(match.fit(bench, stale), [])

    def test_haiku_proof_fits_an_ember_run_of_the_same_version(self):
        self.proof_fits_a_run_on_the_other_route("haiku-direct", "ember-openrouter")

    def test_ember_proof_fits_a_haiku_run_of_the_same_version(self):
        self.proof_fits_a_run_on_the_other_route("ember-openrouter", "haiku-direct")


if __name__ == "__main__":
    unittest.main()
