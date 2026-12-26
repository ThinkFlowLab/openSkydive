"""The bridge, with what the driver says of each turn of the wheel on stderr. For turn_probe.py."""

import sys

from openskydive_bridge import __main__ as bridge, instant_agent
from openskydive_bridge.page_wheel import page_moved
from openskydive_bridge.pointer import png_size

ended, moved = instant_agent.InstantAgent._ended, page_moved


async def told_ended(self, kind, content, binding):
    texts = " / ".join(block.get("text", "")[:900].replace("\n", " | ") for block in content if block.get("type") == "text")
    sizes = [png_size(str(block["data"])) for block in content if block.get("type") == "image"]
    result = await ended(self, kind, content, binding)
    if self._step.turn is not None or self._step.seen is not None:
        print(f"TOLD place={self._step.seen and self._step.seen.place} pictures={sizes} -> {result[0]} code={self._step.code[-420:] if self._step.seen else ''!r} said={texts}", file=sys.stderr, flush=True)
    return result


def told_moved(before, after):
    result = moved(before, after)
    print(f"TOLD moved {png_size(before)} {png_size(after)} -> {result}", file=sys.stderr, flush=True)
    return result


instant_agent.InstantAgent._ended, instant_agent.page_moved = told_ended, told_moved
sys.exit(bridge.main())
