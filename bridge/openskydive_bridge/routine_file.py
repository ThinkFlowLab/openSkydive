"""The routines of this computer's user, in a file beside the timers."""

from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import kept_file
from .commands.routines import LONGEST_NAME, MOST_STEPS, key
from .instant import MAX_CHARS

MOST_ROUTINES = 20
Step = Annotated[str, Field(min_length=1, max_length=MAX_CHARS)]


class Routine(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid", hide_input_in_errors=True)
    name: str = Field(min_length=1, max_length=LONGEST_NAME)
    steps: list[Step] = Field(min_length=1, max_length=MOST_STEPS, repr=False)


class Kept(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)
    version: int = Field(ge=1, le=1)
    routines: list[Routine] = Field(max_length=MOST_ROUTINES)

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len({key(routine.name) for routine in self.routines}) != len(self.routines):
            raise ValueError("duplicate routine name")
        return self


def load(path: Path) -> list[Routine]:
    record = kept_file.read(path)
    if record is None:
        return []
    try:
        return Kept.model_validate(record).routines
    except ValueError:
        raise kept_file.Unreadable("unrecognized routines") from None


def named(routines: list[Routine], name: str) -> Routine | None:
    return next((routine for routine in routines if key(routine.name) == key(name)), None)


def save(path: Path, routines: list[Routine], check: Callable[[], None]) -> None:
    if routines:
        kept_file.replace(path, Kept(version=1, routines=routines).model_dump_json(), check)
        return
    check()
    path.unlink()
