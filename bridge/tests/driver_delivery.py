"""How the computer-use driver (8f79c0b) delivers a read on one connection, for stand-in desktops.

From its own contract test, tests/regression/compatibility/test_mcp_default_diff_delivery.py
(test_plain_stdio_client_gets_diffs_across_calls_and_between_writes), and its renderer
(interaction/read/presentation/rendering/document/formatting.py, delivery/diff/pipeline.py):

* the first read of a scope on a connection is delivered whole ("Tree: full");
* a later read is delivered against what the connection was last given of that scope: only the
  header and "Tree: unchanged" when nothing changed, or "Tree: diff" and the changed lines;
* ``full=True`` delivers the whole tree again, and it becomes the new base;
* an action's reply is its receipt ("Action [dispatched]: ...") followed by the observation the
  driver makes after the write, delivered the same way, which also becomes the new base. The two are text blocks
  of their own (``receipt_blocks``), at 8f79c0b (Linux) and at a42ba92 (Windows and macOS): interface_adapter/mcp/
  runtime.py emits an observation unmerged, and output.py joins only texts that are both marked to be merged.

The changed lines are written here as "~" and the line; the real diff marks them in its own way.
What matters for the code under test is that neither a diff nor "unchanged" holds the whole tree.
"""

import re

FULL = "Tree: full"
_ELEMENT_READ = re.compile(r"\.element\((\d+)\)\.read\(\)$")


def element_read(code: str) -> int | None:
    """The element a read of one element (``app.element(N).read()``) reads, or None for any other code."""
    found = _ELEMENT_READ.search(code.strip())
    return int(found.group(1)) if found else None


def element_reply(tree: str, number: int) -> str | None:
    """A read of one element, as the driver at 8f79c0b answered it on Linux (12-22): "Element N:", "Tree: full"
    and the element's own line, every time (it is not delivered against an earlier read, and it does not move
    the window's base). None when the tree does not show the element."""
    for line in split(tree)[1].splitlines():
        for segment in line.strip().lstrip("+~").split(" | "):
            if re.match(rf"{number} \S", segment.strip()):
                return (f"Element {number}:\n{FULL}\n{segment.strip()}\n"
                        "Window tree partial: Related objects remain unread within this node/depth/time budget.\n"
                        "Captured details available.\n")
    return None


def split(tree: str) -> tuple[str, str]:
    """The header (the lines before "Tree: full") and the body after it."""
    head, marker, body = tree.partition(FULL + "\n")
    return (head, body) if marker else ("", tree)


class Delivery:
    def __init__(self):
        self.base: str | None = None  # the body the connection was last given
        self.actions = 0

    def deliver(self, tree: str, *, full: bool = False) -> str:
        head, body = split(tree)
        base, self.base = self.base, body
        if full or base is None:
            return tree
        if body == base:
            return head + "Tree: unchanged\n"
        old = set(base.splitlines())
        changed = [line for line in body.splitlines() if line not in old]
        return head + "Tree: diff\n" + "".join(f"~{line.strip()}\n" for line in changed)

    def read(self, code: str, tree: str) -> str:
        return self.deliver(tree, full="full=True" in code.replace(" ", ""))

    def receipt(self, target: str, verb: str, tree: str) -> str:
        """An action's reply as one text: the receipt, then the observation after the write."""
        return "\n".join(self.receipt_blocks(target, verb, tree))

    def receipt_blocks(self, target: str, verb: str, tree: str) -> list[str]:
        """An action's reply as the driver sends it: the receipt and the observation, each a text block."""
        self.actions += 1
        return [f"Action [dispatched]: #{self.actions} Window 0 {target} / {verb}.", self.deliver(tree)]
