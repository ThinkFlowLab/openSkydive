"""The bridge, with what it knows of the front window on stderr for each request. For bridge_probe.py."""

import subprocess
import sys

from openskydive_bridge import __main__ as bridge, instant, instant_agent, session

step, parse = session.Session._instant_step, instant_agent._joined_text


def front_now() -> str:
    asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True).stdout.strip()
    really = subprocess.run(["lsappinfo", "info", "-only", "name", "-only", "pid", asn], capture_output=True, text=True).stdout.split()
    state = instant._mac_front_state()
    return f"NSWorkspace says {state}, its window {instant._mac_front_window(state[1])}; lsappinfo says {really}"


async def told_step(self, command):
    made = await step(self, command)
    print(f"TOLD {command.text!r} planned={made is not None}; {front_now()}", file=sys.stderr, flush=True)
    return made


def told_text(content):
    text = parse(content)
    if "ambiguous" in text or "Effect: " in text:
        print("TOLD driver " + repr(text)[:1500] + " ... " + repr(text)[-600:], file=sys.stderr, flush=True)
    return text


session.Session._instant_step, instant_agent._joined_text = told_step, told_text
sys.exit(bridge.main())
