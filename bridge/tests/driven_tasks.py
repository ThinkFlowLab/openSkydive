"""Tasks another agent drives, one after another, on one helper process: its worker keeps the names of the code it ran."""

import asyncio
import contextlib
import io
from types import SimpleNamespace

from .test_driving import Driven


class Clicked:
    """The computer, an app and an element at once: every method but the reads is a click it counts."""

    text = "a b"

    def __init__(self):
        self.clicks = 0

    def app(self, name):
        return self

    def element(self, number):
        return self

    def read(self):
        return self

    def click(self, *args, **options):
        self.clicks += 1


class Helper:
    """Runs each step for real in one namespace, until a reset that does not fail."""

    def __init__(self):
        self.failing, self.resets, self.ran = False, 0, []
        self.computer = Clicked()
        self._names = {"computer": self.computer}

    async def call(self, title, code, *, front_keys=False):
        self.ran.append(code)
        with contextlib.redirect_stdout(io.StringIO()):
            exec(code, self._names)
        return {"content": []}

    async def reset(self):
        self.resets += 1
        if not self.failing:
            self._names = {"computer": self.computer}
        return SimpleNamespace(isError=self.failing)

    @contextlib.asynccontextmanager
    async def turn(self):
        yield


class DrivenTasks(Driven):
    def __init__(self, **options):
        super().__init__(Helper(), **options)
        self.tasks = self.steps = 0

    @property
    def clicks(self) -> int:
        return self.desk.computer.clicks

    async def task(self, mode, *codes, title="Go on", allow=False) -> tuple[list[str], str]:
        """One task of its own: what became of each step (``asked`` for one that waits for your answer, which ends the
        task, unless ``allow``: then you say yes), and what you are told at its end."""
        self.tasks += 1
        name, outcomes = f"t{self.tasks}", []
        await self.send("drive", task=name, text="Go on", mode=mode)
        for code in codes:
            self.steps += 1
            asked = len(self.of("confirm"))
            await self.step((title, code), number=self.steps, task=name)
            await self.until(lambda: self.answer(self.steps) or len(self.of("confirm")) > asked)
            if self.answer(self.steps) is None and allow:
                await self.send("answer", task=name, id=self.of("confirm")[-1].fields["id"], allow=True)
                await self.answered(self.steps)
            elif self.answer(self.steps) is None:
                await self.send("stop", task=name)
                await asyncio.sleep(0.01)
                return [*outcomes, "asked"], ""
            outcomes.append(self.answer(self.steps).outcome)
        ended = len(self.of("done"))
        await self.send("finish", task=name, summary="Finished")
        await self.until(lambda: len(self.of("done")) > ended)
        return outcomes, self.of("done")[-1].fields["summary"]
