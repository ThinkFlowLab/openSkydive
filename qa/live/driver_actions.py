"""What the driver did in one benchmark run and how long each action took, from the driver's own log.

That log also holds the code of each call and text of the screen. Only times and the fixed words below leave this module.
"""

import ast
import json
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

VARIABLE = "COMPUTER_USE_LOG_DIR"
OTHER = "other"
UNSHOWN = "read, not shown"
POLL = "accessibility read, not shown"  # of read(until_text=...), which shows only its last
VIEWS = {"tree": "accessibility read", "image": "screenshot", "both": "accessibility read and screenshot"}
INPUTS = {"pointer_sequence": "pointer", "key_sequence": "keys", "native_action": "control action",
          "native_value_replace": "control action", "global_input": "real mouse or keyboard", "app_drag": "drag"}
OPERATIONS = {"ObserveUI": UNSHOWN, "ObserveDesktop": UNSHOWN, "ObserveElement": "accessibility read",
              "ObserveText": "accessibility read", "ObserveDrag": "drag", "FindElement": "find control",
              "ResolveElement": "find control", "DiscoverApps": "list apps", "DiscoverWindows": "list windows",
              "ActOnElement": "input", "ExecuteAction": "input", "UIPointer": "pointer", "UIKeyboard": "keys",
              "ComputerInput": "real mouse or keyboard", "AppDragInput": "drag", "ReopenApplication": "open app"}
METHODS = frozenset({"click", "double_click", "type_text", "paste", "press_key", "scroll", "drag", "begin_drag", "release",
                     "move_to", "move_and_observe", "preview", "perform_action", "focus", "reopen", "open", "list_apps",
                     "read", "read_text", "read_details", "sleep"})
KINDS = ("execution_start", "execution_end", "sdk_operation_start", "sdk_operation_end", "observation_captured", "command_start")
HEAD = 80  # characters of a line that show its kind; most lines are long traces of other kinds


@dataclass
class _Timed:
    start: float
    end: float
    error: bool = True  # until its end is read

    def ended(self, ms: float, error: bool) -> None:
        self.end, self.error = self.start + ms / 1000, error

    def times(self, began: float) -> dict[str, float | bool]:
        return {"start_s": round(self.start - began, 3), "s": round(self.end - self.start, 3), "error": self.error}


@dataclass
class _Action(_Timed):
    kind: str = OTHER


@dataclass
class _Call(_Timed):
    does: list[str] = field(default_factory=list)
    actions: dict[str, _Action] = field(default_factory=dict)


def log_folder(env: Mapping[str, str]) -> Path:
    """Where the driver writes its log. It stays there: some CI jobs upload a benchmark's whole results folder."""
    return Path(env.get(VARIABLE) or Path.home() / ".computer-use" / "logs")


def methods(code: str) -> list[str]:
    """The driver's methods that a call's code names, each once, in the order they are written."""
    try:
        calls = [node for node in ast.walk(ast.parse(code)) if isinstance(node, ast.Call)]
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return []
    named = [(call.end_lineno, call.end_col_offset, call.func.attr) for call in calls
             if isinstance(call.func, ast.Attribute) and call.func.attr in METHODS]
    return list(dict.fromkeys(name for *_, name in sorted(named)))


def _event(line: str) -> tuple[float, dict] | None:
    """One line's time and content, or None when it is of another kind or damaged."""
    if not any(f'"kind":"{kind}"' in line[:HEAD] for kind in KINDS):
        return None
    try:
        event = json.loads(line)
        return datetime.fromisoformat(event["timestamp"]).timestamp(), event
    except (ValueError, KeyError, TypeError):
        print("A damaged line of the driver's log is left out", file=sys.stderr)
        return None


def _events(path: Path) -> Iterator[tuple[float, dict]]:
    with path.open(encoding="utf-8", errors="replace") as lines:
        yield from filter(None, map(_event, lines))


def _name(call: _Call, action: _Action | None, event: dict) -> None:
    """Names an action by what a later event says of it: the view that a read showed, or the input that was sent."""
    match event["kind"]:
        case "observation_captured" if action and action.kind in (UNSHOWN, POLL):
            action.kind = VIEWS.get(event["scope"].rpartition(":")[2], action.kind)
        case "command_start" if call.actions:
            latest = next(reversed(call.actions.values()))  # a command does not name its action: they run one at a time
            if event["method"] == "execute":
                latest.kind = INPUTS.get(event["params"]["command"]["kind"], latest.kind)
            elif event["method"] == "inspect" and latest.kind == UNSHOWN:
                latest.kind = POLL


def _note(call: _Call, at: float, event: dict, ended: float) -> None:
    """Adds what one event says to the call it belongs to."""
    action = call.actions.get(event.get("operationId", ""))
    match event["kind"]:
        case "sdk_operation_start":
            call.actions[event["operationId"]] = _Action(at, max(at, ended), kind=OPERATIONS.get(event["operationType"], OTHER))
        case "sdk_operation_end" if action:
            action.ended(event["durationMs"], event.get("status") != "ok")
        case "execution_end":
            call.ended(event["durationMs"], event["isError"])
        case _:
            _name(call, action, event)


def _calls(path: Path, ended: float) -> Iterator[_Call]:
    calls: dict[int, _Call] = {}
    for at, event in _events(path):
        number = event.get("executionId")
        if event["kind"] == "execution_start":
            calls[number] = _Call(at, ended, does=methods(event["code"]))
        elif number in calls:
            _note(calls[number], at, event, ended)
    for call in calls.values():
        for action in call.actions.values():
            action.end = max(action.start, min(action.end, call.end))
        yield call


def _read(folder: Path, began: float, ended: float) -> list[dict]:
    # ponytail: a second openSkydive at work on this computer is counted too; tell the sessions apart if that matters
    recent = [path for path in folder.iterdir() if path.suffix == ".jsonl" and path.stat().st_mtime >= began]
    found = [call for path in recent for call in _calls(path, ended) if began <= call.start <= ended]
    return [{**call.times(began), "does": call.does,
             "actions": [{"kind": action.kind, **action.times(began)} for action in call.actions.values()]}
            for call in sorted(found, key=lambda call: call.start)]


def read(folder: Path, began: float, ended: float) -> list[dict] | None:
    """The driver's calls that began within a run, in order; one that was cut off lasts until the run ended.
    None when the log cannot be understood: that must not cost the benchmark's record of a paid run."""
    try:
        return _read(folder, began, ended)
    except (KeyError, TypeError, AttributeError, ValueError, OSError) as error:
        print(f"The driver's log was not read: {type(error).__name__}", file=sys.stderr)
        return None
