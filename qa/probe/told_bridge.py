"""The bridge, with what the driver says of each turn of the wheel on stderr, and its pictures in a folder. For turn_probe.py."""

import base64
import itertools
import os
import sys
from pathlib import Path

from openskydive_bridge import __main__ as bridge, instant_agent
from openskydive_bridge.page_wheel import page_moved
from openskydive_bridge.pointer import png_size

ended, moved, number = instant_agent.InstantAgent._ended, page_moved, itertools.count(1)
out = Path(os.environ["TOLD_OUT"])


async def told_ended(self, kind, content, binding):
    n = next(number)
    pictures = [str(block["data"]) for block in content if block.get("type") == "image"]
    for k, picture in enumerate(pictures):
        (out / f"{n:02}-{k}.png").write_bytes(base64.b64decode(picture))
    texts = " / ".join(block.get("text", "")[:700].replace("\n", " | ") for block in content if block.get("type") == "text")
    step = self._step
    result = await ended(self, kind, content, binding)
    if step.turn is not None or step.seen is not None:
        print(f"TOLD {n} {'look' if step.turn else step.code[:140]!r} pictures={[png_size(p) for p in pictures]} -> {result[0]} said={texts}", file=sys.stderr, flush=True)
    return result


def told_moved(before, after):
    result = moved(before, after)
    print(f"TOLD moved {png_size(before)} {png_size(after)} -> {result}", file=sys.stderr, flush=True)
    return result


instant_agent.InstantAgent._ended, instant_agent.page_moved = told_ended, told_moved
sys.exit(bridge.main())
