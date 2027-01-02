"""Asking the user before a risky step, and matching answers to questions."""

import asyncio
import re
import sys
import unicodedata
from itertools import count

from .chords import RISKY_CHORDS, Pressed, shown_chord
from .gate import _fold, risky_verb
from .messages import Message

PLAIN_QUESTION = Message("ask.goOn")
PLAIN_ALLOW = Message("allow.allow")
TAKE_OVER_ALLOW = Message("allow.takeOver")

# Risky verbs as step titles often carry them, and as a question should.
_INSTRUCTIONS = {
    "sending": "Send",
    "deleting": "Delete",
    "paying": "Pay",
    "submitting": "Submit",
    "purchasing": "Purchase",
    "buying": "Buy",
    "entering": "Enter",
    "typing": "Type",
    "emptying": "Empty",
    "removing": "Remove",
    "posting": "Post",
    "publishing": "Publish",
    "transferring": "Transfer",
    "confirming": "Confirm",
}
# The verbs a button shows in the interface's language; any other is the model's word.
_ON_BUTTONS = {*_INSTRUCTIONS.values(), "Run", "Press", "Click", "Overwrite", "Save"}

# First words that read as "no" on the button that says yes, a line for each language gate.py asks in.
_READS_AS_NO = frozenset(_fold(word) for word in (
    "cancel cancels canceling cancelling skip skips skipping decline declines declining reject rejects rejecting "
    "refuse refuses refusing deny denies denying dismiss dismisses dismissing abort aborts aborting stop stops stopping "
    "no not never do don't dont "  # "do" as in "do not"
    "cancelar cancela cancele anular anula anule rechazar rechaza rechace omitir omite no "  # Spanish
    "cancelar cancela cancele anular recusar recusa recuse rejeitar rejeita rejeite não "  # Portuguese
    "annuler annule annulez refuser refuse refusez rejeter rejette rejetez ne "  # French
    "abbrechen stornieren storniere ablehnen lehne überspringen nicht "  # German
    "annulla annullare disdici disdire rifiuta rifiutare salta saltare non "  # Italian
    "annuleer annuleren weiger weigeren niet "  # Dutch
    "anuluj anulować odrzuć odrzucić pomiń pominąć nie "  # Polish
    "отмени отменить отмените отмена отклони отклонить отклоните пропусти пропустить пропустите не "  # Russian
    "скасуй скасуйте скасувати скасування відхили відхилити відхиліть пропусти пропустити пропустіть не "  # Ukrainian
    "iptal reddet atla "  # Turkish
    "batal batalkan membatalkan tolak menolak lewati jangan tidak "  # Indonesian
    "avbryt avbryta avböj avböja avvisa neka hoppa inte "  # Swedish
    "रद्द अस्वीकार"  # Hindi
).split())


# These are written without spaces between words, or with the verb last: a title's first word need not be its verb.
_CJK = re.compile("[\u3005-\u30ff\u3400-\u9fff\uac00-\ud7af\uff66-\uff9f\U00020000-\U0003ffff]")


def _verb_and_rest(title: str) -> tuple[str, str]:
    """The title's first word, reworded as an instruction if it is a known -ing form, and what follows it."""
    first, _, rest = title.strip().partition(" ")
    return _INSTRUCTIONS.get(first.lower(), first), rest.strip()


def instruction(title: str) -> str:
    """The title as an instruction, without the mark at its end. The bridge's own words are one already."""
    return title if isinstance(title, Message) else " ".join(_verb_and_rest(title)).rstrip(".!?… ").strip()


def question_for(title: str) -> str:
    """The step title turned into a question, such as "Send the reply?"."""
    step = instruction(title)
    if isinstance(step, Message):
        return Message("ask.question", step=step)
    return f"{step}?" if step else PLAIN_QUESTION


def take_over_question(title: str, keys_into: str | None = None) -> Message:
    """Asking for your mouse and keyboard for this step, such as "Take over your mouse and keyboard to click Save?".

    keys_into: the app in front, for a step whose keys go to whichever app that is.
    """
    step = instruction(title)
    if step and not isinstance(step, Message):
        step = step[0].lower() + step[1:]
    question = Message("ask.takeOver", step=step) if step else Message("ask.takeOverPlain")
    return Message("ask.keysGoTo", question=question, app=keys_into) if keys_into else question


def naming_keys(question: str, pressed: Pressed) -> str:
    """The question with what each shortcut of the step does, which the step's title may not say."""
    for chord in pressed.known:
        question = Message("ask.pressesAgain" if chord in pressed.again else "ask.presses", question=question,
                           keys=shown_chord(chord, sys.platform), does=RISKY_CHORDS[chord])
    return Message("ask.pressesUnread", question=question) if pressed.unread else question


def _known_verb(word: str) -> bool:
    return word.capitalize() in _INSTRUCTIONS.values() or risky_verb(word)


def _reads_as_no(word: str) -> bool:
    return _fold(unicodedata.normalize("NFC", word).rstrip(".,:;!?…").replace("’", "'")) in _READS_AS_NO


def allow_label(title: str) -> str:
    """The word on the button that lets the step run: its verb, or a plain word when that may be no verb or reads as "no"."""
    verb, _ = _verb_and_rest(title)
    if not verb or _reads_as_no(verb) or (_CJK.search(title) and not _known_verb(verb)):
        return PLAIN_ALLOW
    label = verb.capitalize()
    return Message(f"allow.{label.lower()}") if label in _ON_BUTTONS else label


def allow_for(title: str, pressed: Pressed) -> str:
    """``allow_label``, but a plain word where the title's verb is not what makes the step one to ask about."""
    verb, _ = _verb_and_rest(title)
    return PLAIN_ALLOW if (pressed.known or pressed.unread) and not isinstance(title, Message) and not _known_verb(verb) else allow_label(title)


# What the model is told of a call a new instruction withdrew, in every mode: not run, and why.
STEERED_NOTE = "Not run: the user gave a new instruction, which comes next. Read it before acting again."
# What a model is told, after what was not done, once the user said no to it: the one text for every question. "Do something
# else" alone was taken as leave to do the same in another way. The start comes first: a long task's record keeps only that.
AFTER_NO = ("Do not do it in another way: not with another button, menu, shortcut, command or app, and not in smaller steps. Do not ask for it "
            "again. Still do each part of the request that does not need it. Then finish, and tell the user what was not done because they "
            "said no. Only when the user says something new about it, do as they then say.")


class Confirmations:
    """Open questions, each waiting for the answer that carries its id."""

    def __init__(self):
        self._ids = count(1)
        self._open: dict[str, asyncio.Future[bool]] = {}
        self.withdrawals = 0  # how many times questions were withdrawn, asked or not yet (``withdraw``)

    def open(self) -> tuple[str, "asyncio.Future[bool]"]:
        request_id = f"c{next(self._ids)}"
        answer = asyncio.get_running_loop().create_future()
        self._open[request_id] = answer
        answer.add_done_callback(lambda _: self._open.pop(request_id, None))
        return request_id, answer

    @property
    def waiting(self) -> bool:
        """Whether a question is on screen now."""
        return bool(self._open)

    def withdraw(self) -> int:
        """Answer every open question no: what it asked about was planned for an instruction that changed.
        How many there were; an answer that comes for one later does nothing. A call that began before this and
        has not run yet (one waiting out a pause, before or after its question) is not asked about or run either
        (``withdrawals``, read by the Authorizer)."""
        self.withdrawals += 1
        open_now = [pending for pending in self._open.values() if not pending.done()]
        for pending in open_now:
            pending.set_result(False)
        return len(open_now)

    def pending(self, request_id: str) -> "asyncio.Future[bool] | None":
        """The answer an open question waits for, or None once it is answered or withdrawn (or never was)."""
        pending = self._open.get(request_id)
        return pending if pending is not None and not pending.done() else None

    def answer(self, request_id: str, allow: bool) -> None:
        pending = self._open.get(request_id)
        if pending is not None and not pending.done():
            pending.set_result(allow)
