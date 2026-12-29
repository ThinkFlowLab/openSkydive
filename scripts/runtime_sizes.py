"""Prints what takes space in the bundled Python runtime: one row per package, the standard library and each folder."""

# Usage: <runtime's own python> -B -s scripts/runtime_sizes.py <runtime root> [--summary <file>]
# The root must be the runtime of the Python that runs this script: its folders come from sysconfig. With --summary the
# same table is appended to that file as Markdown (a workflow passes $GITHUB_STEP_SUMMARY).

import argparse
import platform
import sys
from dataclasses import dataclass
from pathlib import Path

from prune_runtime import MIB, Entry, Layout, own_layout, relative, walk

SHOWN = 20
STDLIB = "standard library"
ROOT_FILES = "files in the root"


@dataclass(frozen=True)
class Row:
    name: str
    size: int
    files: int


def row_name(sp: tuple[str, ...], stdlib: tuple[str, ...], entry: Entry) -> str:
    parts = entry.parts
    if len(parts) > len(sp) and parts[: len(sp)] == sp:
        return parts[len(sp)]
    if parts[: len(stdlib)] == stdlib:
        return STDLIB
    if len(parts) == 1:
        return ROOT_FILES
    return f"{parts[0]}/"


def measure(layout: Layout) -> list[Row]:
    """Every file of the runtime in exactly one row, largest first."""
    sp = relative(layout, layout.site_packages)
    stdlib = relative(layout, layout.stdlib)
    sizes: dict[str, list[int]] = {}
    for entry in walk(layout.root):
        sizes.setdefault(row_name(sp, stdlib, entry), []).append(entry.size)
    rows = [Row(name, sum(found), len(found)) for name, found in sizes.items()]
    return sorted(rows, key=lambda row: (-row.size, row.name))


def shown_rows(rows: list[Row]) -> list[Row]:
    """The largest rows, then one for the rest and one for the total."""
    rest = rows[SHOWN:]
    return [
        *rows[:SHOWN],
        Row(f"{len(rest)} more rows", sum(row.size for row in rest), sum(row.files for row in rest)),
        Row("total", sum(row.size for row in rows), sum(row.files for row in rows)),
    ]


def text_table(rows: list[Row]) -> str:
    lines = [f"{'MiB':>9} {'files':>7}  part"]
    lines += [f"{row.size / MIB:9.2f} {row.files:7d}  {row.name}" for row in shown_rows(rows)]
    return "\n".join(lines) + "\n"


def markdown_table(rows: list[Row], system: str) -> str:
    table = shown_rows(rows)
    lines = [f"### Agent runtime sizes on {system}", "", "| MiB | Files | Part |", "| ---: | ---: | :--- |"]
    lines += [f"| {row.size / MIB:.2f} | {row.files} | {row.name} |" for row in table[:-1]]
    total = table[-1]
    lines.append(f"| **{total.size / MIB:.2f}** | **{total.files}** | **{total.name}** |")
    return "\n".join(lines) + "\n\n"


def append_markdown(rows: list[Row], summary: Path, system: str) -> None:
    """Appends the Markdown table to the file, keeping what it already holds."""
    with summary.open("a", encoding="utf-8") as out:
        out.write(markdown_table(rows, system))


def system_name(system: str) -> str:
    """The system as the docs name it, from platform.system()."""
    match system:
        case "Darwin":
            return "macOS"
        case _:
            return system


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--summary", type=Path, help="a Markdown file to append the table to")
    args = parser.parse_args()
    layout = own_layout()
    asked = args.root.resolve()
    if asked != layout.root:
        sys.exit(f"Run this with the python of {asked}; this one belongs to {layout.root}.")
    if sys.prefix != sys.base_prefix:
        sys.exit(f"{layout.root} is a virtual environment, not a bundled runtime.")
    rows = measure(layout)
    print(text_table(rows), end="")
    summary: Path | None = args.summary
    match summary:
        case Path():
            append_markdown(rows, summary, f"{system_name(platform.system())} {platform.machine()}")
        case None:
            pass


if __name__ == "__main__":
    main()
