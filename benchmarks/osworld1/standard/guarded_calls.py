"""Record what each SDK tool call returned, inside one computer-port step. Nothing here refuses, stops or changes a call.

The standard path does not police the agent (README "What the standard runtime enforces, and what it records"). This
module keeps only a record: <state>/action-receipts.jsonl, one JSON line per SDK tool call, in call order, written after
the call returns, with typed fields only:

- ``seq``: this session's call count, from 1;
- ``tool``: ``computer_use``, ``computer_use_reset`` or ``other``;
- ``parsed``: whether the program parsed as Python (a read of the code for this record only, never a check on it);
- ``actions``: the SDK input actions the program names, as written and in source order (a loop body's action is
  written once), from a fixed list of names;
- ``intents`` and ``statuses``: the SDK's own receipts (``_meta.computer-use.receipts``), in order, unknown values as
  ``other``;
- ``isError``: the result's flag, or null if the call raised (its exception is passed on unchanged).

No code, text, coordinate, image or value is written. A failure to write the record is ignored; the call's result is
returned exactly as the SDK gave it. The SDK calls are run one at a time, in the order they were made, as before.
"""
import ast
import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path

try:                                   # diagnostics only (sdk_typed_log.py beside this file); none if it is absent
    import sdk_typed_log
except ImportError:
    sdk_typed_log = None


TOOLS = frozenset({"computer_use", "computer_use_reset"})
#: The SDK's input actions (computer_use desktop SDK), as a program names them.
ACTIONS = frozenset({"click", "drag", "scroll", "press_key", "type_text", "paste", "open_menu", "perform_action",
                     "focus", "close_window", "reopen"})
#: The SDK's receipt intents and statuses; anything else is recorded as "other".
INTENTS = frozenset({"click", "drag", "scroll", "key", "insert", "replace", "paste", "openMenu", "action", "focus",
                     "closeWindow", "reopen"})
STATUSES = frozenset({"verified", "dispatched"})
CAP = 256                              # at most this many names per list in one row


def _known(value, names):
    return value if isinstance(value, str) and value in names else "other"


def written_actions(name, inputs):
    """(parsed, [action names as written, in source order]) for one call; never raises."""
    code = inputs.get("code") if name == "computer_use" and isinstance(inputs, dict) else None
    if not isinstance(code, str):
        return False, []
    try:
        tree = ast.parse(code)
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                 and node.func.attr in ACTIONS]
        calls.sort(key=lambda node: (node.func.end_lineno or 0, node.func.end_col_offset or 0))
        return True, [node.func.attr for node in calls[:CAP]]
    except Exception:                  # SyntaxError, RecursionError, ValueError (NUL), MemoryError: recorded as unparsed
        return False, []


def receipt_fields(result):
    """(intents, statuses, isError) of one SDK result, typed; ([], [], None) if there is none."""
    if result is None:
        return [], [], None
    raw = result.model_dump(mode="json", by_alias=True, exclude_none=True)
    meta = (raw.get("_meta") or {}).get("computer-use") if isinstance(raw, dict) else None
    receipts = meta.get("receipts") if isinstance(meta, dict) else None
    rows = [row if isinstance(row, dict) else {} for row in receipts[:CAP]] if isinstance(receipts, list) else []
    return ([_known(row.get("intent"), INTENTS) for row in rows], [_known(row.get("status"), STATUSES) for row in rows],
            bool(raw.get("isError")) if isinstance(raw, dict) else None)


class CallJournal:
    def __init__(self, state, journal):
        self.state, self.journal = Path(state), journal
        self.seq = 0
        self.lock = asyncio.Lock()

    def write(self, seq, name, written, result):
        with suppress(Exception):
            intents, statuses, is_error = receipt_fields(result)
            row = {"seq": seq, "tool": name if name in TOOLS else "other", "parsed": written[0],
                   "actions": written[1], "intents": intents, "statuses": statuses, "isError": is_error}
            self.journal.write(json.dumps(row, separators=(",", ":")) + "\n")
            self.journal.flush()
            os.fsync(self.journal.fileno())

    def attach(self, toolkit):
        """Record every call of the toolkit's connection; the toolkit, its tools and the calls are left as they are."""
        original = toolkit.connection.call
        if getattr(original, "call_journal", None) is self:
            return
        if sdk_typed_log is not None:              # diagnostics only: typed result fields, the result unchanged
            original = sdk_typed_log.wrap(self.state, original)

        async def recorded(name, inputs):
            async with self.lock:
                self.seq += 1
                seq, written, result = self.seq, written_actions(name, inputs), None
                try:
                    result = await original(name, inputs)
                    return result
                finally:
                    self.write(seq, name, written, result)

        recorded.call_journal = self
        toolkit.connection.call = recorded
