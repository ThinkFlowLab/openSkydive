"""What the newest computer-use commit on develop means for our patches: prints a report, or nothing when the pin is that commit.

Usage: driver_develop.py <checkout with the full history of develop>
The pin is never changed here: scripts/computer-use-patches/UPGRADING.md says how a person moves it.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import computer_use_patches as cup

# GitHub takes at most 65,536 characters in an issue.
MOST_COMMITS = 100
MOST_REASON_LINES = 3


def sort_patches(checkout: Path, commit: str, patches: "list[Path]") -> "dict[str, tuple[str, str]]":
    """For each patch in order: "applies", "upstream has it" or "conflict", and git's reason for a conflict."""
    found: "dict[str, tuple[str, str]]" = {}
    with tempfile.TemporaryDirectory(prefix="driver-develop-") as folder:
        index = str(Path(folder) / "index")
        cup.git(checkout, "read-tree", commit, index=index)
        for patch in patches:
            applied = cup.git(checkout, "apply", "--cached", patch=patch, index=index, check=False)
            if applied.returncode == 0:
                found[patch.name] = ("applies", "")
            elif cup.git(checkout, "apply", "--cached", "--reverse", "--check", patch=patch, index=index,
                         check=False).returncode == 0:
                found[patch.name] = ("upstream has it", "")
            else:
                found[patch.name] = ("conflict", "\n".join(cup.reason(applied).splitlines()[:MOST_REASON_LINES]))
    return found


def report(checkout: Path, pin: str, newest: str, patches: "list[Path]") -> str:
    if newest == pin:
        return ""
    found = sort_patches(checkout, newest, patches)
    applies = sum(state == "applies" for state, _ in found.values())
    commits = cup.git(checkout, "log", "--no-merges", "--format=%h %s", f"{pin}..{newest}").stdout.splitlines()
    listed = "\n".join(commits[:MOST_COMMITS]).replace("~~~", "")
    rest = commits[MOST_COMMITS:]
    more = [f"and {len(rest)} more", ""] if rest else []
    lines = [f"The driver's develop branch is at `{newest}`. openSkydive uses `{pin}`.", "",
             f"{applies} of {len(found)} patches apply. A patch after a conflicting one can fail only because of it.", ""]
    for state, title in (("upstream has it", "Delete: upstream has the change"), ("conflict", "Make again or delete")):
        named = [(name, why) for name, (is_, why) in found.items() if is_ == state]
        if named:
            lines += [f"## {title}", "", *(f"- `{name}`" + (f"\n  ```\n  {why.replace(chr(10), chr(10) + '  ')}\n  ```" if why else "")
                                           for name, why in named), ""]
    # In a code block, so that a commit title cannot mention anyone or link anything.
    lines += ["## New commits", "", "~~~~text", listed, "~~~~", "", *more, "To upgrade, follow scripts/computer-use-patches/UPGRADING.md."]
    return "\n".join(lines)


def main(argv: "list[str]") -> int:
    if len(argv) != 2:
        print(__doc__, file=sys.stderr)
        return 2
    checkout = Path(argv[1]).resolve()
    newest = cup.git(checkout, "rev-parse", "HEAD").stdout.strip()
    text = report(checkout, cup.driver_ref(), newest, cup.patches())
    if text:
        print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
