"""Long texts of the driver's are read on another thread, so that a pause, a stop and the overlay go on meanwhile.

What an app shows can be of any length, and a page writes its own. The event loop must not be held up by it, but much of
what reads a result does so in the middle of something that may not wait: the gate's labels, the task's checks. So a long
result is read before it is passed on (``read_ahead``), and those find what they need worked out already. Nothing is
decided before that. A tree that takes more work than any window's is not read to the end (``element_labels.MAX_WORK``), and
what may do harm is then asked about. A caller that can wait has a text read ``aside`` instead.
"""

import asyncio
import contextvars
import functools
import logging
import threading
from collections.abc import Callable, Iterable, Iterator
from typing import Any, TypeVar

T = TypeVar("T")
LONG = 20_000  # characters; a shorter text is read where it is needed, in some hundredths of a second at most
_LOG = logging.getLogger(__name__)
_readers: list[Callable[[str], Any]] = []
_ahead: tuple[str, dict[Callable[[str], Any], Any]] = "", {}  # the last long text, and what each reader made of it
_given_up: contextvars.ContextVar[threading.Event | None] = contextvars.ContextVar("given_up", default=None)


class GivenUp(Exception):
    """Whoever asked for this is gone: the run was paused or stopped."""


async def aside(work: Callable[..., T], *given: Any) -> T:
    """``work(*given)``, on another thread when a text among what is given is long."""
    if not any(isinstance(one, str) and len(one) > LONG for one in given):
        return work(*given)
    return await on_a_thread(work, *given)


async def on_a_thread(work: Callable[..., T], *given: Any) -> T:
    gone = threading.Event()
    context = contextvars.copy_context()
    context.run(_given_up.set, gone)
    try:
        return await asyncio.get_running_loop().run_in_executor(None, functools.partial(context.run, work, *given))
    finally:
        gone.set()


def go_on() -> None:
    """Ends the work here once nobody waits for its result any more."""
    gone = _given_up.get()
    if gone is not None and gone.is_set():
        raise GivenUp


def while_wanted(parts: Iterable[T]) -> Iterator[T]:
    """These parts of a long text, one by one, until nobody waits for the result any more."""
    for part in parts:
        go_on()
        yield part


def ahead(read: Callable[[str], T]) -> Callable[[str], T]:
    """A reader whose result for the last long text is kept from ``read_ahead``. It must not change what it returned."""
    _readers.append(read)

    @functools.wraps(read)
    def reader(text: str) -> T:
        known, made = _ahead
        return made[read] if len(text) == len(known) and read in made and text == known else read(text)

    return reader


async def read_ahead(text: str) -> None:
    global _ahead
    if len(text) > LONG and text != _ahead[0]:
        _ahead = text, await aside(_read_all, text)


def _read_all(text: str) -> dict[Callable[[str], Any], Any]:
    made = {}
    for read in _readers:
        try:
            made[read] = read(text)
        except GivenUp:
            raise
        except Exception as error:  # noqa: BLE001 - it is read again where it is needed, and fails there
            _LOG.info("Reading a long result ahead failed: %s", type(error).__name__)
    return made


def read_answers_ahead(connection: Any) -> None:
    """Have what this connection to the driver brings back read ahead."""
    call = getattr(connection, "call", None)
    if call is None or getattr(call, "reads_ahead", False):
        return

    @functools.wraps(call)
    async def reading(*given: Any, **options: Any) -> Any:
        answer = await call(*given, **options)
        # As element_labels.result_text reads it: a picture counts as an empty text.
        texts = (getattr(block, "text", None) for block in getattr(answer, "content", None) or ())
        await read_ahead("\n".join(text if isinstance(text, str) else "" for text in texts))
        return answer

    reading.reads_ahead = True
    connection.call = reading
