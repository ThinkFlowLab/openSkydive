"""The bridge, with a line on stderr for what each instant command was made of. For bridge_probe.py."""

import sys

from openskydive_bridge import __main__ as bridge, instant, session

build, step = instant.build_step, session.Session._instant_step


def told_build(intent, **given):
    made = build(intent, **given)
    print(f"TOLD build {intent.action} target={given['target']} scope={given['scope']} -> {made and made.code[:60]!r}", file=sys.stderr, flush=True)
    return made


async def told_step(self, command):
    front = None
    try:
        front = self._instant_target()
    except Exception as error:  # noqa: BLE001 - a probe writes down what went wrong
        front = repr(error)
    made = await step(self, command)
    print(f"TOLD step {command.text!r} instant={self._instant} private={self._private} front={front} -> {made is not None}", file=sys.stderr, flush=True)
    return made


async def told_without(self, command):
    done = await without(self, command)
    print(f"TOLD without_model {command.text!r} -> {done}; instant={self._instant} brain_stopped={self._brain_stopped} private={self._private}", file=sys.stderr, flush=True)
    return done


without = session.Session._without_model
instant.build_step, session.Session._instant_step, session.Session._without_model = told_build, told_step, told_without
sys.exit(bridge.main())
