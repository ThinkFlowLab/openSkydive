"""Whether a password that was typed is known to be whole, by what the driver said of it.

Until it is, the Authorizer sends nothing that could submit it, and the task does not end as done.
"""

import re
import sys

# What the driver says of text it sent (scripts/computer-use-patches/0103): a password field shows fewer signs than were
# typed, or shows them all. Many fields show nothing that can be counted.
_SENT = r"^Action \[dispatched\]: [^\n]*?/ (?:insert|replace)\. "
PASSWORD_NOT_WHOLE = re.compile(_SENT + r"Dispatched the addressed keyboard messages\. The password field did not take every "
                                r"character\.", re.M)
PASSWORD_UNCERTAIN = re.compile(_SENT + r"[^\n]*?Whether the password field took every character cannot be told\.", re.M)
_WHOLE = re.compile(_SENT + r"Dispatched the addressed keyboard messages\. The password field took every character\.")
_FIRST_ACTION = re.compile(r"^Action \[.*", re.M)

NOT_CONFIRMED = ("Not run: a password was typed, and it is not confirmed that its field took every character. Until it is, nothing "
                 "that could submit it is sent. If the result said that the field did not take every character, clear the field "
                 "and type the password once more, as a step of its own. Otherwise end here: tell the user that you could not "
                 "confirm the password, and ask them to look at the password field, then to tell you to go on. Do not say "
                 "that the password was entered or that they are signed in.")


class TypedPassword:
    def __init__(self) -> None:
        self.unconfirmed = False
        self._step: str | None = None  # the step that types one, until its result
        self._before = False

    def typing(self, code: str) -> None:
        """This step types a password, and is sent next."""
        self._step, self._before, self.unconfirmed = code, self.unconfirmed, True

    def not_sent(self) -> None:
        if self._step is not None:
            self._step, self.unconfirmed = None, self._before

    def ran(self, code: str, worked: bool, said: str) -> None:
        """A step's result. Only the step that typed the password can confirm it."""
        if PASSWORD_NOT_WHOLE.search(said) or PASSWORD_UNCERTAIN.search(said):
            self.unconfirmed = True
        elif code == self._step and worked:
            # Text of the page may follow the driver's own line. Only the driver for Windows counts the signs.
            first = _FIRST_ACTION.search(said)
            self.unconfirmed = sys.platform == "win32" and (first is None or _WHOLE.match(first[0]) is None)
        if code == self._step:
            self._step = None
