"""Stands in for the bridge as a process: answers each task at once, and asks before one whose text is "risky"."""

import json
import os
import sys


def say(kind: str, task: str, **fields: object) -> None:
    line = json.dumps({"dir": "event", "type": kind, "task": task, **fields}, ensure_ascii=False) + "\n"
    sys.stdout.buffer.write(line.encode("utf-8"))
    sys.stdout.buffer.flush()


def main() -> None:
    sys.stdout.buffer.write(b"not a line of the protocol\n")
    for line in sys.stdin.buffer:
        match json.loads(line):
            case {"dir": "command", "type": "start", "task": task, "text": "risky"}:
                say("confirm", task, id="c1", question="Delete “it”?", allow="Delete")
            case {"dir": "command", "type": "start" | "follow_up" as kind, "task": task, "text": text}:
                say("done", task, summary=f"{kind} {text} brain={os.environ.get('OPENSKYDIVE_BRAIN', '')}", steps=0)
            case {"dir": "command", "type": "answer", "task": task, "allow": allow}:
                say("done", task, summary=f"answered {allow}", steps=0)


if __name__ == "__main__":
    main()
