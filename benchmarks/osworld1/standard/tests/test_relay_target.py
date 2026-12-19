"""The internal relay address the participant accepts: exactly the route tags Nullius gives a unit's attempt."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from std_common import Missing, relay_target  # noqa: E402

#: A Nullius checkout's app/ folder (read only), from OSD_NULLIUS_APP. Its runner names a unit's attempt with
#: ``Run.tag_of``. Unset, the test that asks it is skipped.
NULLIUS_APP = Path(os.environ["OSD_NULLIUS_APP"]) if os.environ.get("OSD_NULLIUS_APP") else None
RUN_PY = NULLIUS_APP / "nullius/standard/runner/run.py" if NULLIUS_APP else None
#: Unit indexes and attempt counts asked of ``tag_of``: a single attempt, and three (``--attempts 3``).
INDEXES, REPEATS = (0, 3, 42, 9999), (1, 3)

# Run in a child with -B -I so the Nullius checkout gets no bytecode and this process no Nullius modules. A run's
# attempts are 1..repeat (run.py:1325, ``range(1, self.repeat + 1)``), so those are the only ones asked of ``tag_of``.
_PROBE = """
import json, sys, types
sys.dont_write_bytecode = True
sys.path.insert(0, sys.argv[1])
from nullius.standard.runner.run import Run
tags = {}
for repeat in (%r):
    run = types.SimpleNamespace(repeat=repeat)
    tags[repeat] = [Run.tag_of(run, i, r) for i in (%r) for r in range(1, repeat + 1)]
print(json.dumps(tags))
""" % (REPEATS, INDEXES)


def internal(path, host="relay", port=":8080", scheme="http", tail=""):
    return f"{scheme}://{host}{port}{path}{tail}"


def nullius_tags():
    """The tags the Nullius checkout in OSD_NULLIUS_APP gives, by attempt count, or why they cannot be had here."""
    if RUN_PY is None:
        return None, "set OSD_NULLIUS_APP to a Nullius checkout's app/ folder to run"
    if not RUN_PY.is_file():
        return None, f"no Nullius runner at {RUN_PY} (OSD_NULLIUS_APP)"
    done = subprocess.run([sys.executable, "-B", "-I", "-c", _PROBE, str(NULLIUS_APP)],
                          capture_output=True, text=True, timeout=120)
    if done.returncode:
        last = (done.stderr.strip().splitlines() or ["no output"])[-1]
        return None, f"the Nullius runner in OSD_NULLIUS_APP did not import here: {last}"
    return {int(k): v for k, v in json.loads(done.stdout).items()}, None


class RelayTarget(unittest.TestCase):
    def test_pinned_nullius_tags_are_accepted(self):
        tags, why = nullius_tags()
        if tags is None:
            self.skipTest(why)
        self.assertEqual(tags[1][:2], ["u0000", "u0003"])  # one attempt: no suffix
        self.assertEqual(tags[3][3:6], ["u0003r1", "u0003r2", "u0003r3"])  # three attempts: r1..r3 on every unit
        for repeat, names in tags.items():
            for tag in names:
                with self.subTest(repeat=repeat, tag=tag):
                    self.assertEqual(relay_target(internal(f"/{tag}/v1")), ("relay", 8080))

    def test_pinned_literal_tags(self):
        # Nullius run.py:1521-1523: tag_of(i, r) = f"u{i:04d}" + (f"r{r}" if self.repeat > 1 else "").
        # With three attempts, unit 3's first attempt is http://relay:8080/u0003r1/v1 (backends/container.py:1242).
        for tag in ("u0000", "u0003", "u9999", "u0003r1", "u0003r2", "u0003r3", "u0042r10", "u0001r123"):
            with self.subTest(tag=tag):
                self.assertEqual(relay_target(internal(f"/{tag}/v1")), ("relay", 8080))

    def test_other_internal_addresses_are_refused(self):
        bad = [internal(p) for p in (
            "/u0003r0/v1",      # no attempt 0: attempts count from 1
            "/u0003r01/v1",     # no leading zero
            "/u0003r/v1",       # r with no digits
            "/u0003rN/v1",
            "/u0003rr1/v1",
            "/u0003r1x/v1",
            "/u0003R1/v1",
            "/u0003r1r2/v1",
            "/u0003r\u0661/v1",  # a non-ASCII digit
            "/u003r1/v1",       # three-digit index
            "/u003/v1",
            "/u00003/v1",       # five-digit index
            "/u00003r1/v1",
            "/U0003r1/v1",
            "/u0003r1/x/v1",    # an extra path segment
            "/x/u0003r1/v1",
            "/u0003r1/v1/",     # a trailing slash
            "/u0003r1/v2",
            "/u0003r1",
            "/u0003r1/",
        )]
        bad += [
            internal("/u0003r1/v1", tail="?a=1"),
            internal("/u0003r1/v1", tail="#f"),
            internal("/u0003r1/v1", port=":8081"),
            internal("/u0003r1/v1", port=""),
            internal("/u0003r1/v1", host="relay2"),
            internal("/u0003r1/v1", host="relay.example"),
            internal("/u0003r1/v1", host="10.0.0.2"),
            internal("/u0003r1/v1", host="user@relay"),
            internal("/u0003r1/v1", host="user:pw@relay"),
            internal("/u0003r1/v1", scheme="https"),
        ]
        for url in bad:
            with self.subTest(url=url):
                with self.assertRaises(Missing):
                    relay_target(url)

    def test_local_fixture_branch_is_unchanged(self):
        self.assertEqual(relay_target("http://127.0.0.1:41234/u0003r1/v1"), ("127.0.0.1", 41234))
        self.assertEqual(relay_target("http://127.0.0.1:41234/route_A-1/v1"), ("127.0.0.1", 41234))
        for url in ("http://127.0.0.1/route/v1", "http://127.0.0.1:41234/a/b/v1", "http://127.0.0.1:41234/route/v1/"):
            with self.subTest(url=url):
                with self.assertRaises(Missing):
                    relay_target(url)


if __name__ == "__main__":
    unittest.main()
