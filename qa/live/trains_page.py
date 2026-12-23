"""The browse task's page: a mock travel site on this Mac whose state the suite reads from the server."""

import datetime as dt
import json
from pathlib import Path

from form_page import DryPage

PAGE = Path(__file__).with_name("trains_page.html")
VIEWS, CITIES = ("home", "trains", "hotels"), ("Berlin", "Hamburg", "Munich")
FRIDAY = 4


def day_name(day: dt.date) -> str:
    return f"{day:%A} {day.day} {day:%B}"


def next_friday(today: dt.date) -> dt.date:
    """The Friday of the week after this one."""
    return today + dt.timedelta(days=7 - today.weekday() + FRIDAY)


class TrainsPage(DryPage):
    def __init__(self, today: dt.date) -> None:
        super().__init__()
        fridays = (-7, 0) if today.weekday() < FRIDAY else (0, 7)  # "next Friday" can mean either of the next two
        self.days = tuple(day_name(next_friday(today) + dt.timedelta(days=n)) for n in sorted((*fridays, -1, 1)))
        self.state = {"view": "home", "city": "", "day": ""}

    def document(self) -> bytes:
        return PAGE.read_text(encoding="utf-8").replace("/*DAYS*/[]", json.dumps(self.days)).encode()

    def apply(self, op: dict) -> None:
        allowed = {"view": VIEWS, "city": CITIES, "day": self.days}.get(str(op.get("op")), ())
        with self._lock:
            self.ops.append(op)
            if op.get("value") in allowed:
                self.state[op["op"]] = op["value"]
