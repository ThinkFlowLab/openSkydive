"""Diagnostics only: typed fields of each original SDK tool result, as the SDK returned it.

Writes one JSON line per call to <state>/sdk-results.jsonl (0600, append, no symlink): fixed vocabularies, counts,
booleans and milliseconds only - never text, code, paths, positions, images or values. Any failure to record is
ignored, and the result is returned unchanged."""
import json
import os
import time

# Each field's declared SDK values (computer_use errors.public_error_code, failure effects, impact dispatch and
# coverage, progress completion); anything else is recorded as "other".
_CODES = frozenset({"stale_target", "outside_window_scope", "snapshot_expired", "ambiguous_target", "blocked_by_modal",
                    "element_not_found", "observation_incomplete", "input_unavailable", "permission_required",
                    "unsupported_operation", "desktop_unavailable", "invalid_request", "execution_failed",
                    "execution_unknown", "connection"})
_TARGETS = frozenset({"Computer", "App", "Element", "Window", "request", "read"})
_EFFECTS = frozenset({"none", "possible", "unknown", "contentPossible", "contextOnly"})
_DISPATCH = frozenset({"dispatched", "notDispatched", "unknown"})
_COVERAGE = frozenset({"complete", "partial"})
_COMPLETION = frozenset({"finished", "unknown"})
_STATUSES = frozenset({"verified", "dispatched"})
_INTENTS = frozenset({"click", "drag", "scroll", "key", "insert", "replace", "paste", "openMenu", "action", "focus",
                      "closeWindow", "reopen"})
_CAP = 128


def _one(value, names):
    if value is None:
        return None
    return value if isinstance(value, str) and value in names else "other"


def _known(row, key, names):
    return _one(row.get(key) if isinstance(row, dict) else None, names)


def typed(name, raw):
    """The typed summary of one result (result.model_dump(mode="json", by_alias=True))."""
    meta = (raw.get("_meta") or {}).get("computer-use") if isinstance(raw, dict) else None
    meta = meta if isinstance(meta, dict) else {}
    receipts = meta.get("receipts")
    failure = meta.get("failure") if isinstance(meta.get("failure"), dict) else {}
    impact = failure.get("impact") if isinstance(failure.get("impact"), dict) else None
    attempts = impact.get("attempts") if impact and isinstance(impact.get("attempts"), list) else []
    rows = [a for a in attempts if isinstance(a, dict)]
    actual = [a.get("actual") if isinstance(a.get("actual"), dict) else None for a in rows]
    return {"t": round(time.time(), 3), "tool": name if name in ("computer_use", "computer_use_reset") else "other",
            "isError": bool(raw.get("isError")) if isinstance(raw, dict) else None,
            "meta": bool(meta), "receipts": len(receipts) if isinstance(receipts, list) else None,
            # In receipt order, unknown names masked.
            "statuses": [_known(r, "status", _STATUSES) for r in receipts[:_CAP]] if isinstance(receipts, list) else [],
            "intents": [_known(r, "intent", _INTENTS) for r in receipts[:_CAP]] if isinstance(receipts, list) else [],
            "progress": isinstance(meta.get("progress"), dict),
            "completion": _one(meta["progress"].get("completion"), _COMPLETION)
            if isinstance(meta.get("progress"), dict) else None,
            "terminal_diagnostic": "terminalDiagnostic" in meta,
            "failure": bool(failure), "code": _one(failure.get("code"), _CODES),
            "target": _one(failure.get("target"), _TARGETS),
            "effect": _one(failure.get("effect"), _EFFECTS), "receipt_flag": bool(failure.get("receipt")),
            "impact": impact is not None, "attempts": len(rows),
            "dispatch": [_known(a, "dispatch", _DISPATCH) for a in rows[:_CAP]],
            "actual_null": [x is None for x in actual[:_CAP]],
            "coverage": [_known(x, "coverage", _COVERAGE) if x else None for x in actual[:_CAP]]}


def wrap(state, original):
    """``original`` (the toolkit connection's call) with each result's typed summary appended before it returns."""
    path = os.path.join(str(state), "sdk-results.jsonl")

    async def observed(name, inputs):
        started = time.monotonic()
        result = await original(name, inputs)
        ms = round((time.monotonic() - started) * 1000)          # the SDK call alone, before this module's dump
        try:
            raw = result.model_dump(mode="json", by_alias=True, exclude_none=True)
            row = dict(typed(name, raw), ms=ms)
            line = (json.dumps(row, separators=(",", ":")) + "\n").encode("ascii")
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
            try:
                os.write(fd, line)
            finally:
                os.close(fd)
        except Exception:
            pass
        return result
    return observed
