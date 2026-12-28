"""Local schedules shared with the desktop alarm window."""

import json
import math
import os
import tempfile
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal, Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .commands.timers import Request
from .voice_models import _hold

CAPACITY = 20
MAX_BYTES = 65536
SNOOZE_SECONDS = 540
STAMP = "%Y-%m-%dT%H:%M"
Allowed = Callable[[], bool]


class Unreadable(Exception):
    """The schedule cannot be changed without risking existing entries."""


class Entry(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", hide_input_in_errors=True)
    id: str = Field(min_length=1, max_length=64)
    kind: Literal["timer", "alarm", "reminder"]
    due: int | None = Field(default=None, ge=0, le=253402300799)
    at: str | None = None
    text: str = Field(default="", max_length=160, repr=False)

    @model_validator(mode="after")
    def valid_time(self) -> Self:
        if len(self.model_fields_set & {"due", "at"}) != 1 or (self.due is None and self.at is None):
            raise ValueError("one time required")
        if self.at is not None and datetime.strptime(self.at, STAMP).strftime(STAMP) != self.at:
            raise ValueError("invalid wall time")
        return self

    def remaining(self, now: datetime) -> int:
        if self.due is not None:
            return self.due - int(now.timestamp())
        assert self.at is not None
        return math.ceil((datetime.strptime(self.at, STAMP) - now.replace(tzinfo=None)).total_seconds())


class Schedule(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)
    version: int = Field(ge=1, le=1)
    timers: list[Entry] = Field(max_length=CAPACITY)

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len({item.id for item in self.timers}) != len(self.timers):
            raise ValueError("duplicate timer ID")
        return self


class Deadline(BaseModel):
    kind: Literal["timer", "alarm", "reminder"]
    local: str


def _deadline(item: Entry) -> Deadline:
    if item.at is not None:
        return Deadline(kind=item.kind, local=item.at.replace("T", " "))
    assert item.due is not None
    try:
        local = datetime.fromtimestamp(item.due).strftime("%Y-%m-%d %H:%M:%S")
    except (ValueError, OSError, OverflowError) as error:
        raise Unreadable("deadline outside local clock range") from error
    return Deadline(kind=item.kind, local=local)


class Result(BaseModel):
    status: Literal["ok", "missing", "ambiguous", "full", "not_ringing"]
    count: int
    seconds: int | None = None
    deadlines: tuple[Deadline, ...] = ()


def _unique_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    record = dict(pairs)
    if len(record) != len(pairs):
        raise Unreadable("duplicate schedule key")
    return record


def load(path: Path) -> Schedule:
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_BYTES + 1)
    except FileNotFoundError:
        return Schedule(version=1, timers=[])
    if len(raw) > MAX_BYTES:
        raise Unreadable("schedule exceeds size limit")
    try:
        record = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_pairs)
        return Schedule.model_validate(record)
    except (ValueError, RecursionError):
        raise Unreadable("unrecognized schedule") from None


def _check(allowed: Allowed) -> None:
    if not allowed():
        raise InterruptedError("timer operation stopped")


@contextmanager
def _locked(path: Path, allowed: Allowed) -> Iterator[None]:
    deadline = time.monotonic() + 2
    with path.with_suffix(".lock").open("a+b") as lock:
        while time.monotonic() < deadline:
            _check(allowed)
            try:
                release = _hold(lock)
                break
            except (BlockingIOError, PermissionError):
                time.sleep(min(0.02, max(0.0, deadline - time.monotonic())))
        else:
            raise TimeoutError("timer schedule busy")
        try:
            yield
        finally:
            release()


def _save(path: Path, schedule: Schedule, allowed: Allowed) -> None:
    _check(allowed)
    if not schedule.timers:
        path.unlink()
        return
    file = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".timers-", delete=False)
    staged = Path(file.name)
    try:
        with file:
            file.write(schedule.model_dump_json(exclude_none=True).encode())
            file.flush()
            os.fsync(file.fileno())
        _check(allowed)
        os.replace(staged, path)
    finally:
        staged.unlink(missing_ok=True)


def _new(request: Request, now: datetime) -> Entry:
    key = uuid4().hex
    if request.kind == "alarm":
        assert request.at is not None
        at = datetime.combine(now.date(), request.at)
        if at <= now.replace(tzinfo=None):
            at += timedelta(days=1)
        return Entry(id=key, kind="alarm", at=at.strftime(STAMP))
    if request.seconds is None or request.kind not in ("timer", "reminder"):
        raise ValueError("expected a timer or reminder with a duration")
    return Entry(id=key, kind=request.kind, due=math.ceil(now.timestamp()) + request.seconds, text=request.text)


def _existing(items: list[Entry], request: Request, now: datetime) -> Result:
    matches = [item for item in items if item.kind == "timer"]
    if len(matches) != 1:
        return Result(status="ambiguous" if matches else "missing", count=len(items))
    item = matches[0]
    if request.kind == "remaining":
        return Result(status="ok", count=len(items), seconds=max(0, item.remaining(now)))
    items.remove(item)
    return Result(status="ok", count=len(items))


def _snooze(items: list[Entry], now: datetime, kind: Literal["timer", "alarm"]) -> Result:
    matches = [item for item in items if item.kind == kind]
    due = [item for item in matches if item.remaining(now) <= 0]
    if not due:
        return Result(status="not_ringing" if matches else "missing", count=len(items))
    if len(due) != 1:
        return Result(status="ambiguous", count=len(items))
    item = due[0]
    items[items.index(item)] = item.model_copy(update={"due": math.ceil(now.timestamp()) + SNOOZE_SECONDS, "at": None})
    return Result(status="ok", count=len(items))


def _apply(items: list[Entry], request: Request, now: datetime) -> Result:
    if request.kind in ("snooze", "snooze_timer"):
        return _snooze(items, now, "alarm" if request.kind == "snooze" else "timer")
    if request.kind in ("remaining", "stop"):
        return _existing(items, request, now)
    if request.kind == "list":
        return Result(status="ok", count=len(items), deadlines=tuple(map(_deadline, items)))
    if len(items) >= CAPACITY:
        return Result(status="full", count=len(items))
    items.append(_new(request, now))
    return Result(status="ok", count=len(items))


def execute(path: Path, request: Request, now: datetime, allowed: Allowed) -> Result:
    _check(allowed)
    with _locked(path, allowed):
        schedule = load(path)
        outcome = _apply(schedule.timers, request, now)
        if outcome.status == "ok" and request.kind not in ("list", "remaining"):
            _save(path, schedule, allowed)
        return outcome
