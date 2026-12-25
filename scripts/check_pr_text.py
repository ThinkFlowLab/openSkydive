"""Checks the title and description in a pull request event file against .github/pull_request_template.md."""

import json
import re
import sys
from pathlib import Path

TEMPLATE = Path(__file__).resolve().parents[1] / ".github" / "pull_request_template.md"
TITLE = re.compile(r"\[(Fix|Feat|Docs|CI|Chore)\] \S.*")
COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
# ponytail: a "## " line inside a pasted code block ends its section early; skip fenced blocks if that misfires.
HEADING = re.compile(r"^## +(.+?)[ \t]*$", re.MULTILINE)
# The lines that close a description, after any list marker GitHub draws: under any heading, they are not its answer.
# Descriptions already open on GitHub have "AI tools used:" at the end of an "I read every line of the diff" box.
CLOSING = re.compile(r"(?:[-*+]|\d+[.)])[ \t]+"
                     r"(?:\[[ xX]\][ \t]+(?:`scripts/test\.sh` passes|I read every line of the diff)|AI tools used:)")
AI_TOOLS = re.compile(r"AI tools used:[ \t]*\S")


def read_event(path: Path) -> tuple[str, str]:
    pull = json.loads(path.read_text(encoding="utf-8"))["pull_request"]
    return pull["title"], (pull["body"] or "").replace("\r\n", "\n")


def sections(markdown: str) -> dict[str, str]:
    """The text under each `## ` heading, without comments; a heading written twice has both texts."""
    parts = HEADING.split(COMMENT.sub("", markdown))
    found: dict[str, str] = {}
    for heading, text in zip(parts[1::2], parts[2::2]):
        found[heading] = found.get(heading, "") + text
    return found


def own_lines(written: str, untouched: str) -> list[str]:
    """The lines an author added under a heading: not the template's lines there, and not its closing lines."""
    given = {line.strip() for line in untouched.splitlines()}
    return [line for line in map(str.strip, written.splitlines())
            if line and line not in given and not CLOSING.match(line)]


def title_problems(title: str) -> list[str]:
    if TITLE.fullmatch(title):
        return []
    return ["Title: start with [Fix], [Feat], [Docs], [CI] or [Chore], then say what changes for the user."]


def section_problems(body: str, template: str) -> list[str]:
    written, wanted = sections(body), sections(template)
    missing = [f'Section "{heading}" is missing. Keep every heading of the template.'
               for heading in wanted if heading not in written]
    unfilled = [f'Section "{heading}" is not filled in.'
                for heading, untouched in wanted.items()
                if heading in written and not own_lines(written[heading], untouched)]
    return missing + unfilled


def ai_tools_problems(body: str) -> list[str]:
    if AI_TOOLS.search(COMMENT.sub("", body)):
        return []
    return ['After "AI tools used:" write "none", or the tool and what it did.']


def problems(title: str, body: str, template: str) -> list[str]:
    return title_problems(title) + section_problems(body, template) + ai_tools_problems(body)


def main(argv: list[str]) -> int:
    title, body = read_event(Path(argv[1]))
    found = problems(title, body, TEMPLATE.read_text(encoding="utf-8"))
    if not found:
        print("The title and the description follow the template.")
        return 0
    # The pull request's own words are never printed: GitHub reads a log line that starts with :: as a command.
    for number, problem in enumerate(found, 1):
        print(f"{number}. {problem}")
    print('Edit the title or the description and this check runs again. The rules are under "Pull requests" in CONTRIBUTING.md.')
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
