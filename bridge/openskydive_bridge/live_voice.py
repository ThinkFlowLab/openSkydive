"""Cloud live voice: a live model (``live_port.LiveBackend``) hears the user and the screen, and turns
what the user says into the app's own pause, resume, stop and instructions. Off unless the user turns it
on with the overlay's switch; never on in Private mode.

The opt-in GPT-Live preview streams continuously for a bounded session. It can pause a running task locally,
but receives no tools or task history and cannot execute commands. Only its playback goes to the overlay.

Rules for the turn-based providers:

* **The hands stop on this machine.** The local detector (``speech_detect``) holds the run the moment the
  user starts speaking, before any model has heard a word; input from your hands while you speak turns
  that hold into your hands' pause (``Session``), and the end of the turn lets go of the speaking hold only.
* **Short commands are told here.** With a local spotter (``local_words``), a sentence that is only a holding word
  ("停一下", "wait") is acted on here when it ends, and no model hears it (``LOCAL_ACTS``; "继续" and "cancel" are
  recognized too but go to the model, until the recognizer is surer of them): audio waits on this machine
  until the sentence is clearly longer than a command, then goes. A sentence that was no command but might have
  been one, misheard ("听一下", "嗯", "等一下换成第二个"), keeps the task paused when its turn ends with nothing done:
  a failed recognition never sets the hands going again.
* **Only the user's voice asks for anything.** The screen is untrusted: text on it may try to make the
  model call a tool. A call is taken only in the model's reply to a turn the *local* activity detector
  marked as the user speaking (after ``speech_end``, until that reply ends or ``reply_timeout_s``), never
  in a reply to a frame, a note or a tool result. Others are dropped and logged.
* **Words come from the user, not the model.** The text of a task or an instruction is the transcript of
  what the user said, never the model's own text. No transcript, or one too short to be an instruction
  (``too_short``): no task and no instruction (the hands stay stopped). A task runs by itself only when the
  model's text and the transcript say the same (``same_words``); otherwise the transcript waits in the input box
  for the user to run. A resume needs a word for "go on" in the transcript (``asks_to_go_on``).
* **A vague instruction gets a question, not an action.** A task or a change whose transcript names no thing to act on
  ("点它", "点那个按钮", "click it": ``which_one``) is not passed on, whatever the model made of it: the model is asked to
  say a short question aloud instead (``CLARIFY``), and a running task stays paused: the user's answer goes to the
  task as any change, and the task goes on only when they say continue (or press Resume), as after any voice pause. The check is on the user's words, here, not in a prompt, and it is narrow: a sentence with anything that
  tells one thing from another ("那个红色的按钮", "click the blue one") goes on as before.
* **The model can say no yes.** Its tools are stop, pause, resume, steer and start_task (``live_port``).
  It cannot answer a question, allow a step or pick a choice; the checks before each step are untouched.
* **A spoken task is a typed task.** It goes to the app as a ``voice_request`` and the app submits it
  exactly as if the user had typed it: same mode, same scope, same questions.
* **Voice resumes only what voice held.** Not the pause button, your hands, a stop or a question.
* **What is heard and done is shown** in the panel (``voice_intent``). The run log, which holds no user
  content, gets the intent and lengths only.
* **Cost has a hard cap.** Spend in any rolling hour stops at ``cap_usd_per_hour``. Usage comes once per
  reply, when it ends, so a turn is not started, nor goes on, when the last reply's cost would take the hour over
  the cap; and no sentence lasts longer than ``MAX_SPEECH_S``. The spend is kept on disk (``Ledger``), shared by
  every bridge, so a restart, a second bridge or a changed clock does not reset it; an unreadable ledger counts
  as the cap reached.
* **Silence is free.** Audio goes only while the user speaks; the connection opens when they start and
  closes after ``idle_close_s`` without speech. A provider in ``keep_open`` instead stays connected all the while
  voice is on (an open, silent connection costs nothing), so a sentence never waits for one to open; a drop is
  reconnected between sentences, and a connection near the server's session limit is renewed between them. A new connection gets the user's earlier words and the
  task state from this machine, as context marked untrusted (never in the system instruction, never
  the model's own words).
"""

from __future__ import annotations

import asyncio
import base64
import difflib
import hashlib
import json
import logging
import os
import re
import time
import unicodedata
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

from .live_port import INSTRUCTIONS, INTENTS, PAUSE, RESUME, START_TASK, STEER, STOP, TAKES_TEXT, TOOLS, LiveBackend, LiveEvent
from .local_words import Spotter, command_of, sounds_like_a_hold
from .protocol import Event
from .speech_detect import BLOCK_MS, FloorDetector
from .voice_overlap import CONTINUATION_MS, Overlap, acknowledgement, faint_audio, possible_ack, unfinished

log = logging.getLogger(__name__)

CAP_USD_PER_HOUR = 5.0
# A reply that ends with no usage report is billed this much, so the cap still holds: several times what one reply
# cost in the real runs (about $0.005; a 30 s sentence with a full context is about $0.012).
UNREPORTED_REPLY_USD = 0.05
IDLE_CLOSE_S = 60.0
REPLY_TIMEOUT_S = 8.0  # a held turn with no reply by then lets the hands go, and takes no more calls
# The wait counts from the model's word that it has the whole sentence (``progress`` "committed"), not from its end
# here: on a slow line a 15 s sentence reached DashScope 2-8 s late (2026-12-21), and every reply then came within 1 s.
# Until that word, the turn waits while the sentence is still on its way, but never longer than this in all.
REPLY_CAP_S = 30.0
SLOW_SEND_S = 2.0  # speech this far behind on its way to the model: the line is slow, and the bar says so
SLOW_NETWORK = "Slow network: your words are still on their way."
RECONNECT_MAX_S = 30.0  # a connection that keeps failing or dropping is retried at most this far apart
STEADY_S = 10.0  # a connection that lived this long dropped by chance: it is reopened at once
KEEP_TICK_S = 0.5
SUMMARY_LINES = 8
# The shortest transcript taken as a task or an instruction. An instruction names an action and what it acts
# on: in Chinese that is at least four characters ("打开设置", "换成第二个"); in English three words ("open the
# settings"). On 2026-12-18 a synthetic "停一下" was heard as "轻一点" 3 times in 4 and became a steer or a task:
# short sayings are where mishearing turns into a wrong instruction. Stop, pause and resume need no text.
MIN_HAN_CHARS = 4  # also kana and hangul, one each; a Latin word among them counts as two
MIN_WORDS = 3
# Sounds and fillers are not words of an instruction, however many: "uh uh uh", "嗯嗯嗯嗯".
FILLERS = frozenset({"uh", "um", "umm", "er", "erm", "ah", "eh", "oh", "hm", "hmm", "mm", "mhm", "huh"})
FILLER_CHARS = frozenset("嗯啊呃哦唔嘛呀哈噢欸诶")
# A spoken resume needs one of these in what the user said: the screen cannot talk the model into going on. Chinese,
# Japanese and Korean ones are found anywhere in the sentence; English ones only as whole words ("go on" is not in
# "go online", "continue" not in "discontinue").
GO_ON_WORDS = ("继续", "接着", "恢复", "开始吧", "往下", "続け", "계속",
               "continue", "resume", "go on", "carry on", "keep going", "go ahead", "proceed", "unpause")
# A sentence with any of these is no go-on, whatever else it says ("不要继续", "don't go on", "stop, don't resume"). Some
# sentences that mean go on are refused too ("不错，继续"): the task stays paused, and Resume or "继续" lets it go.
NO_WORDS_CJK = ("不", "别", "没", "勿", "莫", "停", "等", "ない", "말", "안 ", "마")
NO_WORDS = frozenset({"no", "not", "don't", "dont", "never", "stop", "wait", "hold", "pause", "cancel", "without",
                      "can't", "cannot", "won't", "shouldn't", "didn't", "doesn't", "isn't", "aren't", "nor"})
SAME_WORDS_RATIO = 0.9  # the model's text and the transcript, normalized, must be this alike to run by itself
# What a command told on this machine may do by itself: hold. Going on and cancelling change what the hands do, and
# the local recognizer gets them right 18 to 20 times in 20 for some words but 2 in 20 for others ("Resume", 2026-12-19):
# until it does better they go to the model, as any sentence, whose resume still needs a word for "go on".
LOCAL_ACTS = frozenset({PAUSE})
COMMAND_MAX_S = 2.0  # a sentence still going after this is no short command: its audio goes to the model from then
COMMAND_MAX_HAN, COMMAND_MAX_WORDS = 6, 4  # nor is one whose words so far are more than these
HELD_NOT_CAUGHT = "Didn't catch that: paused. Say continue, or press Resume"
MAX_SPEECH_S = 30.0  # a sentence longer than this ends here, held, so a loud room cannot keep a turn open
# A vague instruction (``which_one``): a verb that acts on something, and only a pronoun, "this/that" or a generic noun
# for what it acts on. Idea from icode-dive's clarification gate (Apache-2.0); the words and code are ours.
_ACT_ZH = r"(?:点击|点开|点一下|点|按一下|按|选中|选择|选|勾选|勾上|打开|关掉|关闭|删掉|删除|拖动|拖|移动|填|输入|用)"
_THING_ZH = r"(?:按钮|链接|选项|图标|东西|地方|框|项|个|一个)"
_WHICH_ZH = re.compile(
    rf"^(?:请|麻烦|帮我|你)*(?:就|再)?(?:把)?{_ACT_ZH}?(?:一下)?(?:它|他|她|这个|那个|这|那|这里|那里|这儿|那儿|这边|那边)"
    rf"{_THING_ZH}?(?:{_ACT_ZH}(?:一下|掉|了)?)?(?:一下|吧|呀|啊|嘛|了)*$"
    rf"|^(?:请|麻烦|帮我|你)*{_ACT_ZH}(?:一下)?(?:这个|那个)?(?:按钮|链接|选项|图标)(?:一下|吧|呀|啊|嘛)*$")
_WHICH_EN = re.compile(
    r"^(?:please |just |now |ok |okay |so )*(?:click|press|tap|hit|choose|select|pick|open|close|delete|check|drag|use)"
    r"(?: on)?(?: it| that| this| them| here| there| (?:the|that|this|a|an) (?:button|link|option|icon|thing|one|box|item))"
    r"(?: one)?(?: please| now| for me)*$"
    r"|^(?:just |ok |okay |so )*(?:it|that|this|them|here|there|(?:the|that|this) (?:button|link|option|icon|thing|one|box|item))"
    r"(?: one)?(?: please| now)*$")
CLARIFY_ZH = "你指的是哪一个？说说它的名字、颜色或位置。"
CLARIFY_EN = "Which one do you mean? Say its name, colour or where it is."
CLARIFY = ("not done: it does not say which one, and the task is paused. Ask the user aloud, in one short sentence: "
           "{question} Then, if the user says which one, call steer with their words; if they say to go on, call resume.")
CLARIFY_HELD = "Asked which one you mean: paused. Say which, then say continue"
DROPPED_NOT_SPOKEN = "not in reply to the user speaking"
ONE_CALL = "one call per sentence"
OTHER_TASK = "said while another task ran"
STEER_NOT_TAKEN = "not taken: the task goes on as it was"
SPOKEN_OVER = "the user spoke again"
NOT_CAUGHT = "Didn't catch that"
PRIVATE_REFUSAL = "Cloud voice is off in Private mode"
NO_VAD_MODEL = "Cloud voice needs the Silero speech model on this computer (docs/live-voice.md)"
NO_COMMAND_MODEL = "Cloud voice needs the local command model on this computer (docs/live-voice.md)"
CAPPED = "Cloud voice turned off: it reached ${cap:.2f} in the last hour"

_SYLLABLE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")  # kana, Han, hangul: a sound each
_WORD = re.compile(r"[^\W\d_]+(?:'[^\W\d_]+)?")


def _normal(text: str) -> str:
    return unicodedata.normalize("NFKC", text).lower()


def too_short(heard: str) -> bool:
    """Whether a transcript is too short to be taken as an instruction (MIN_HAN_CHARS, MIN_WORDS). Fillers, digits
    and punctuation count for nothing; a sentence that mixes Chinese and English ("打开 Chrome") is counted in
    characters, its Latin words two each."""
    text = _normal(heard)
    syllables = [ch for ch in _SYLLABLE.findall(text) if ch not in FILLER_CHARS]
    words = [w for w in _WORD.findall(_SYLLABLE.sub(" ", text)) if w not in FILLERS]
    if syllables:
        return len(syllables) + 2 * len(words) < MIN_HAN_CHARS
    return len(words) < MIN_WORDS


def which_one(heard: str) -> str | None:
    """The question to ask when a spoken instruction does not say what it acts on ("点它", "点那个按钮", "click it"),
    else None. Narrow on purpose: one thing that tells what is meant ("那个红色按钮", "the save button") and it is None."""
    text = _normal(heard).replace("’", "'")
    zh = re.sub(r"[\s\W_]+", "", "".join(ch for ch in text if ch not in FILLER_CHARS))
    if zh and _SYLLABLE.search(zh) and _WHICH_ZH.match(zh):
        return CLARIFY_ZH
    en = " ".join(w for w in _WORD.findall(text) if w not in FILLERS)
    if en and not _SYLLABLE.search(text) and _WHICH_EN.match(en):
        return CLARIFY_EN
    return None


def joined(first: str, then: str) -> str:
    """Two of the user's sentences as one instruction, in their words: "点那个按钮" + "红色那个" → "点那个按钮，红色那个"."""
    first = first.strip().rstrip("。.!！?？，,;；")
    cjk = bool(_SYLLABLE.search(first + then))
    return f"{first}{'，' if cjk else ', '}{then.strip()}"


def _plain(text: str) -> str:
    return "".join(ch for ch in _normal(text) if ch.isalnum())


def same_words(model_text: str, heard: str) -> bool:
    """Whether the model's text says what the user said, punctuation, case and width aside: nearly the same, not a
    part of it ("a" or "删" is in most sentences)."""
    said, wrote = _plain(heard), _plain(model_text)
    return bool(said) and bool(wrote) and difflib.SequenceMatcher(None, said, wrote).ratio() >= SAME_WORDS_RATIO


def asks_to_go_on(heard: str) -> bool:
    """Whether the user asked to go on: a word for it, and no word that says no (``NO_WORDS``). English words are
    matched whole, so "go online" and "discontinue" are not "go on" and "continue"."""
    text = _normal(heard).replace("’", "'")
    words = _WORD.findall(_SYLLABLE.sub(" ", text))
    if any(word in NO_WORDS for word in words) or any(no in text for no in NO_WORDS_CJK):
        return False
    spaced = " " + " ".join(words) + " "
    return any((f" {go} " in spaced) if go.isascii() else (go in text) for go in GO_ON_WORDS)


@dataclass
class VoiceHands:
    """What voice may do to the app, given by the session. Each returns whether it did anything."""

    running: Callable[[], bool]
    status: Callable[[], str]  # one line on the task, for the context a new connection gets
    pause: Callable[[], bool]
    resume: Callable[[], bool]
    stop: Callable[[], Awaitable[None]]
    steer: Callable[[str], Awaitable[bool]]  # whether the agent took it, once the app sent it on
    soft_hold: Callable[[], bool]  # hold the hands while the user speaks
    release_soft_hold: Callable[[], bool]  # only the speaking hold; any other hold stays
    # Whether the screen may go to the model now: a task runs, is not paused, and every app is shared (not Private mode).
    may_show: Callable[[], bool] = lambda: False
    # Whether voice paused the task (a pause it may resume; not the hold while the user speaks): the model is told.
    paused: Callable[[], bool] = lambda: False
    # Whether the screen may go to the model with a sentence spoken while no task runs: the user's own switch for it,
    # every app shared, not Private mode (``voice_screen``).
    may_show_idle: Callable[[], bool] = lambda: False
    # The picture for this sentence, small (``voice_screen``), or None: taken at speech onset, sent at most once,
    # only once the sentence is the model's. None here: no picture ever.
    picture: Callable[[], Awaitable[bytes | None]] | None = None
    # One line on the running task's progress (its step count and last step), "" when none: the model is told.
    progress: Callable[[], str] = lambda: ""
    # Explicit, per-session consent to negotiate a video track. Each frame also needs its own permission.
    screen_enabled: Callable[[], bool] = lambda: False


@dataclass
class _Turn:
    n: int
    heard: list[str] = field(default_factory=list)
    spoken: bool = False  # speech_end came: the next reply is the reply to this turn
    intents: list[str] = field(default_factory=list)
    done: list[str] = field(default_factory=list)  # the intents that did something
    held: bool = False
    spotting: bool = False  # the spotter has this sentence (until it is finished)
    local: bool = False  # the spotter hears it first: the model gets nothing until it is handed over
    buffer: list[bytes] = field(default_factory=list)
    started: float = 0.0
    keep_hold: bool = False  # it may have been a holding word, misheard: nothing done keeps the task paused
    called: bool = False  # the model made its one call for this sentence: any later call came after a tool result
    playback_only: bool = False  # a reply kept audible through an acknowledgement has no more authority
    progress: float = 0.0  # event-loop time the model last heard more of this sentence
    committed: float = 0.0  # event-loop time the model said it has all of it
    slow: bool = False  # the bar was told the line is slow
    overlapped: bool = False  # still check the final words if playback had to stop before recognition
    withheld: bool = False  # the local command model was loading or failed: nothing of this sentence leaves the computer
    audio_s: float = 0.0  # audio heard on this machine so far: a short command is judged by it, not by the clock
    task_epoch: int = 0  # the task it was said in (``LiveVoice.forget``): its reply never acts on a later one
    asking: bool = False  # it was too vague: the model was asked to say a question, in a reply of its own (``which_one``)
    asked: bool = False  # it was too vague (``which_one``): a running task stays held
    picture: asyncio.Task | None = None  # the picture taken at speech onset (``VoiceHands.picture``)
    picture_of_task: bool = False  # it was taken under the task's switch (else the no-task one): sent only under it
    framed: bool = False  # its picture went to the model (at most one a sentence)


class Ledger:
    """What cloud voice spent, one line per reply, on disk so the hourly cap holds across restarts and bridges.

    Each line keeps the wall time and this machine's monotonic time: within one boot the monotonic time decides how
    old a line is, so setting the clock does not forget spend; after a reboot the wall time does, and a clock set
    back counts the line as new. Lines are appended under a lock, so two bridges add up. A ledger that cannot be
    read counts as the cap reached for an hour (``BROKEN_USD``), then is written again."""

    BROKEN_USD = 1e9

    def __init__(self, path: Path | None, wall: Callable[[], float] = time.time,
                 mono: Callable[[], float] = time.monotonic):
        self._path, self._wall, self._mono = path, wall, mono
        # Without a path, every line; with one, the lines that could not be written: (wall, mono, usd). Spend that
        # was not written still counts here, so the cap holds while the disk refuses.
        self._mine: list[tuple[float, float, float]] = []

    def _entries(self) -> list[tuple[float, float, float]]:
        if self._path is None:
            return self._mine
        try:
            text = self._path.read_text(encoding="utf-8") if self._path.exists() else ""
            return self._parse(text) + self._mine
        except (OSError, ValueError, KeyError, TypeError):
            log.warning("Cloud voice spend ledger unreadable: counted as the cap reached")
            self._write([(self._wall(), self._mono(), self.BROKEN_USD)], append=False)
            return [(self._wall(), self._mono(), self.BROKEN_USD)]

    @staticmethod
    def _parse(text: str) -> list[tuple[float, float, float]]:
        return [(float(e["at"]), float(e["mono"]), float(e["usd"])) for e in map(json.loads, text.splitlines())]

    def _age(self, at: float, mono: float) -> float:
        now_mono = self._mono()
        if 0 <= now_mono - mono <= now_mono:  # the same boot: monotonic time, whatever the clock says
            return now_mono - mono
        return max(0.0, self._wall() - at)

    def _recent(self) -> list[tuple[float, float, float]]:
        return [e for e in self._entries() if self._age(e[0], e[1]) <= 3600]

    def _write(self, entries: list[tuple[float, float, float]], *, append: bool) -> bool:
        if self._path is None:
            return False
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._path, "a", encoding="utf-8") as file:  # never "w": that empties it before the lock
                _lock(file)
                if not append:
                    file.truncate(0)  # under the lock: another bridge's lines are not lost between open and lock
                file.write("".join(json.dumps({"at": at, "mono": mono, "usd": usd}) + "\n" for at, mono, usd in entries))
            return True
        except OSError as error:
            log.info("Cloud voice spend ledger not written: %s", type(error).__name__)
            return False

    def _prune(self) -> None:
        """Drops lines older than an hour: read, kept and written back under one lock, so a line another bridge adds
        meanwhile waits for the lock and is not written over."""
        try:
            with open(self._path, "a+", encoding="utf-8") as file:
                _lock(file)
                file.seek(0)
                entries = self._parse(file.read())
                kept = [e for e in entries if self._age(e[0], e[1]) <= 3600]
                if len(kept) < len(entries):
                    file.truncate(0)
                    file.write("".join(json.dumps({"at": at, "mono": mono, "usd": usd}) + "\n" for at, mono, usd in kept))
        except (OSError, ValueError, KeyError, TypeError) as error:
            log.info("Cloud voice spend ledger not pruned: %s", type(error).__name__)

    def add(self, usd: float) -> None:
        entry = (self._wall(), self._mono(), usd)
        if self._path is None:
            self._mine[:] = [*self._recent(), entry]
            return
        if not self._write([entry], append=True):
            self._mine[:] = [*(e for e in self._mine if self._age(e[0], e[1]) <= 3600), entry]
            return
        if len(self._entries()) > 200:  # old lines go now and then
            self._prune()

    def hour(self) -> float:
        return sum(usd for _, _, usd in self._recent())

    def reserve(self, usd: float, cap: float) -> bool:
        """Check and write together, before another bridge can reserve the same remaining budget."""
        if self._path is None:
            if self.hour() + usd > cap:
                return False
            self.add(usd)
            return True
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._path, "a+", encoding="utf-8") as file:
                _lock(file)
                file.seek(0)
                entries = self._parse(file.read()) + self._mine
                recent = sum(cost for at, mono, cost in entries if self._age(at, mono) <= 3600)
                if not recent + usd <= cap:
                    return False
                file.write(json.dumps({"at": self._wall(), "mono": self._mono(), "usd": usd}) + "\n")
        except (OSError, ValueError, KeyError, TypeError):
            return False
        if len(entries) > 200:
            self._prune()
        return True

    def last(self) -> float:
        """The cost of the last reply in the hour, from any bridge: about what the next one costs."""
        recent = self._recent()
        return recent[-1][2] if recent else 0.0


def _lock(file) -> None:
    try:
        import fcntl
    except ImportError:  # Windows: lines are short appends, which do not interleave
        return
    fcntl.flock(file.fileno(), fcntl.LOCK_EX)  # let go when the file closes


class LiveVoice:
    def __init__(
        self,
        backend_factory: Callable[[], LiveBackend],
        hands: VoiceHands,
        emit: Callable[[Event], None],
        mark: Callable[..., None] = lambda event, **fields: None,
        *,
        cap_usd_per_hour: float = CAP_USD_PER_HOUR,
        idle_close_s: float = IDLE_CLOSE_S,
        clock: Callable[[], float] = time.monotonic,
        detector=None,
        detector_factory: Callable[[], object] | None = None,
        reply_timeout_s: float = REPLY_TIMEOUT_S,
        ledger: Ledger | None = None,
        spotter: Callable[[], Spotter | None] | None = None,
        require_local: bool = False,
    ):
        self._factory = backend_factory
        self.providers: dict[str, Callable[[], LiveBackend]] = {}
        self.provider = "gemini"
        self._hands = hands
        self._emit = emit
        self._mark = mark
        self._cap = cap_usd_per_hour
        self._idle_close_s = idle_close_s
        self._clock = clock
        self.on = False
        self._backend: LiveBackend | None = None
        self._input: asyncio.Task | None = None
        self._connecting: asyncio.Task | None = None
        self._frames: asyncio.Queue[bytes] = asyncio.Queue(maxsize=50)
        self._turns = 0
        self._task_epoch = 0  # counts the tasks that ended (``forget``)
        # The last sentence too vague to act on (``which_one``): (turn, task, words). The very next sentence's task or
        # change is passed on with it, both the user's words: "点那个按钮" + "红色那个" → "点那个按钮，红色那个".
        self._vague: tuple[int, int, str] | None = None
        self._on_epoch = 0  # counts the times voice was turned on or off: a connection begun before is not kept
        self._turn: _Turn | None = None  # the user's turn whose reply may carry intents
        # Sentences the model was given, oldest first, each until its reply ends (``turn_done``): the model answers in
        # order on one socket, so a reply belongs to the oldest. One that is not ``_turn`` the user spoke over.
        self._pending: deque[_Turn] = deque()
        self._reported = False  # a usage report came since the last reply ended
        self._ledger = ledger or Ledger(None)
        self._speech_started = clock()
        self._checked = clock()
        self.spent_usd = 0.0
        self._preview_reserve = 0.0
        self._overlap = Overlap()
        self._preview_words = ""
        self._preview_spotting = False
        self._lines: deque[str] = deque(maxlen=SUMMARY_LINES)  # the user's own words only
        self._last_frame = b""
        self._last_speech = clock()
        self._idle: asyncio.Task | None = None
        # Providers whose connection stays open while voice is on (``_keep_connected``), not closed when idle.
        self.keep_open: frozenset[str] = frozenset()
        self._keeper: asyncio.Task | None = None
        self._behind = False  # the input queue overflowed since the pump last took a frame (``_fell_behind``)
        self._dropping: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._detector = detector or FloorDetector()
        # Built when voice is first wanted (the switch, or audio), not with the bridge: voice off loads no model.
        self._detector_factory = detector_factory
        self._new_detector = detector_factory
        self._reply_timeout_s = reply_timeout_s
        self._waiting: asyncio.Task | None = None
        self._spotter_factory = spotter
        self._spotter: Spotter | None = None
        self._loading: asyncio.Task | None = None
        # All providers require a local VAD in the app. Turn-based providers also check commands locally.
        self._require_local = require_local

    # --- on / off: only the session calls these, for the overlay's switch ------------------------------
    def select_provider(self, name: str) -> str:
        if self.on:
            return "" if name == self.provider else "Turn off cloud voice before switching providers"
        if not self.providers and name == "gemini":
            return ""
        if name not in self.providers:
            return f"Cloud voice is not configured for {name}"
        self.provider = name
        return ""

    def missing_local(self) -> str:
        """Why cloud voice may not be turned on for want of a local model, or "" when nothing is missing (or none is
        required). Without Silero, speech onset would be loudness alone; without the command model, "停" and "wait"
        would be sent whole to the cloud and wait for its reply."""
        if not self._require_local:
            return ""
        from .local_words import available as spotter_available
        from .speech_detect import SileroDetector

        self._load_detector()
        if not isinstance(self._detector, SileroDetector):
            return NO_VAD_MODEL
        if self.provider != "gpt-live" and (self._spotter_factory is None or not spotter_available()):
            return NO_COMMAND_MODEL
        return ""

    def _load_detector(self) -> None:
        if self._detector_factory is not None:
            self._detector, self._detector_factory = self._detector_factory(), None

    def turn_on(self) -> None:
        self._load_detector()
        self.on = True
        self._on_epoch += 1
        if self.provider == "gpt-live":
            # The continuous mic has separate consent. The local VAD cuts playback, never gates the uplink.
            from .live_openai import RELEASE_MS
            from .local_words import available

            self._preview_reserve = 0.0
            # Optional for the continuous preview. A missing recognizer keeps immediate interruption.
            if (self._require_local and self._spotter_factory and self._spotter is None
                    and self._loading is None and available()):
                self._loading = asyncio.create_task(asyncio.to_thread(self._spotter_factory))
            # Keep short pauses within a correction together. Only playback waits, the mic stays live.
            if self._new_detector is not None:
                self._detector.end_blocks = RELEASE_MS // BLOCK_MS
            self._say_state()
            self._emit(Event("voice_ready"))
            return
        if self._spotter_factory is not None and self._spotter is None and self._loading is None:
            self._loading = asyncio.get_running_loop().create_task(asyncio.to_thread(self._spotter_factory))
        if self._require_local and self._loading is not None:
            epoch = self._on_epoch
            self._say_state("Loading local speech recognition…")
            self._loading.add_done_callback(lambda _: self._loaded(epoch))
        else:
            self._say_state()
            self._emit(Event("voice_ready"))
        if self.provider in self.keep_open:
            if self._keeper is not None:
                self._keeper.cancel()
            self._keeper = asyncio.get_running_loop().create_task(self._keep_connected(self._on_epoch))

    def _loaded(self, epoch: int) -> None:
        if not self.on or epoch != self._on_epoch:
            return
        if self._ready_spotter() is None:
            self.on = False
            self._say_state(NO_COMMAND_MODEL)
            return
        self._say_state()
        self._emit(Event("voice_ready"))

    def _ready_spotter(self) -> Spotter | None:
        """The local spotter once it has loaded (off the event loop), else None: until then the model hears all."""
        if self._spotter is None and self._loading is not None and self._loading.done():
            self._spotter = None if self._loading.cancelled() or self._loading.exception() else self._loading.result()
            if self._spotter is None:
                self._spotter_factory = None
            self._loading = None
            self._mark("live_spotter", ready=self._spotter is not None)
        return self._spotter

    def feed(self, pcm: bytes) -> None:
        """The native 20 ms stream. Never keep the command reader waiting for a model."""
        if not self.on:
            return
        if self._input is None or self._input.done():
            self._input = asyncio.create_task(self._pump())
            self._emit(Event("voice_listening"))
        if self._frames.full():
            self._fell_behind()
            return
        self._frames.put_nowait(pcm)

    def _fell_behind(self) -> None:
        """The input queue is full: the pump is stuck, in practice on a send to a slow line. Voice stays on. Never
        splice a delayed fragment into a later instruction: the queued audio goes, the sentence being said is withheld
        (none of it reaches the model now), and its connection goes too, which frees the pump; a kept-open one is
        reopened between sentences. The task is held, as a missed "stop" may be in what went."""
        while not self._frames.empty():
            self._frames.get_nowait()
        turn = self._turn
        if turn is not None and not turn.spoken:
            turn.withheld = True
        self._hands.pause()
        if self._behind:
            return
        self._behind = True
        self._mark("live_input_behind", turn=turn.n if turn is not None else 0, connected=self._backend is not None)
        self._say_state(SLOW_NETWORK)
        if self._backend is not None:
            self._dropping = asyncio.create_task(self._close())

    async def _pump(self) -> None:
        try:
            if self.provider == "gpt-live":
                await self._preview()
                return
            while self.on:
                pcm = await self._frames.get()
                self._behind = False
                await self.listen(pcm)
        except Exception as error:
            log.warning("Voice input stopped: %s", type(error).__name__)
            self._hands.pause()
            await self.turn_off("Voice input stopped. Try again.")

    async def _preview(self) -> None:
        """One timed WebRTC session. Keep handling speech locally even during the handshake."""
        from .live_openai import MIC_USD_PER_MINUTE, PREVIEW_SECONDS, VIDEO_USD_PER_MINUTE

        rate = VIDEO_USD_PER_MINUTE if self._hands.screen_enabled() else MIC_USD_PER_MINUTE
        reserve = rate * PREVIEW_SECONDS / 60
        if not self._ledger.reserve(reserve, self._cap):
            await self.turn_off(CAPPED.format(cap=self._cap))
            return
        # A partial connection can cost money. Reserve the entire window before starting the HTTP request.
        self._preview_reserve = reserve
        self._mark("live_preview_reserved", usd=round(reserve, 4))
        self._say_state("Connecting to GPT-Live…")
        self._connecting = asyncio.create_task(self._open_preview(self._on_epoch))
        stopped = False
        try:
            async with asyncio.timeout(PREVIEW_SECONDS):
                while self.on:
                    pcm = await self._frames.get()
                    backend = self._backend
                    was_voiced = self._detector.voiced_now
                    edges = self._detector.feed(pcm)
                    # Session accepts exactly one 20 ms microphone block per frame.
                    edge = edges[0] if edges else None
                    if edge and edge.kind == "start":
                        if self._hands.running():
                            self._hands.pause()  # only the person may resume it
                        self._preview_words = ""
                        self._preview_spotting = self._ready_spotter() is not None
                        if self._preview_spotting:
                            self._overlap.start(self._clock())
                            self._overlap.protecting = self._clock() < self._overlap.awaiting_until
                        if not self._overlap.checking and not self._overlap.protecting:
                            self._cut_reply()
                    previous = self._preview_words
                    if self._preview_spotting:
                        await self._preview_speech(pcm, edge)
                    stable = self._preview_spotting and bool(previous) and previous == self._preview_words
                    if (backend and self._detector.voiced_now and not edge
                            and not self._overlap.checking and not self._overlap.protecting
                            and (not was_voiced or not stable)):
                        # A new word or renewed speech invalidates a speculative reply. Repeated
                        # cuts on a noisy tail with unchanged words would discard its first syllable.
                        backend.interrupt_playback()
                    if edge and edge.kind != "start":
                        # The continuous track may carry another word even after a quiet gap.
                        # A standalone stop keeps it muted through noise, but not a new request.
                        if not self._preview_spotting:
                            stopped = False
                        elif self._preview_words:
                            stopped = command_of(self._preview_words) in (PAUSE, STOP)
                            if not stopped and not self._overlap.protecting and not acknowledgement(self._preview_words):
                                self._overlap.awaiting_until = self._clock() + REPLY_TIMEOUT_S
                        self._overlap.protecting = False
                        self._preview_words = ""
                        self._preview_spotting = False
                        first = backend.resume_playback() if backend and not stopped else None
                        self._endpoint("")
                        if first:
                            self._play_audio(first)
                    if backend:
                        await backend.audio(pcm)  # includes silence and speech while the assistant talks
        except TimeoutError:
            await self.turn_off("GPT-Live preview ended. Turn it on again to continue.")

    def _endpoint(self, text: str) -> None:
        # Return to the usual deadline as soon as the user supplies the missing words.
        longer = unfinished(text)
        self._detector.continuation_blocks = CONTINUATION_MS // BLOCK_MS if longer else 0
        if self.provider == "gpt-live":
            set_wait = getattr(self._backend, "expect_continuation", None)
            if set_wait:
                # With local words, retain an early answer across a noisy tail without
                # extending the actual listening deadline for a complete sentence.
                set_wait(longer or (self._preview_spotting and bool(text.strip())))

    async def _accept_audio(self, pcm: bytes, *, onset: bool) -> str:
        # Decoding the initial block (including preroll) can occupy the event loop
        # for tens of milliseconds. Let the desktop cancellation and reset run now.
        spotter = self._spotter
        if not onset or not self._hands.running():
            return spotter.accept(pcm)
        try:
            return await asyncio.to_thread(spotter.accept, pcm)
        except asyncio.CancelledError:
            # The decoder can finish after the microphone is switched off. Never
            # reuse that stream in a new session or deliver its late transcript.
            if self._spotter is spotter:
                self._spotter = None
            raise

    async def _preview_speech(self, pcm, edge):
        # This decision affects playback only. The consented WebRTC microphone keeps streaming.
        try:
            if edge and edge.kind == "start":
                self._spotter.begin()
                pcm = edge.preroll
                self._overlap.pending_words = self._overlap.checking
            partial = await self._accept_audio(pcm, onset=edge is not None and edge.kind == "start")
            text = (partial if self._detector.speaking else self._spotter.finish()).strip()
            self._preview_words = text
            # A faint second onset before an answer arrives can itself produce words.
            # Leave playback running only until a louder block or a stop command.
            if self._overlap.protecting and (not faint_audio(pcm) or command_of(text) in (PAUSE, STOP)):
                self._cut_reply()
            if self._detector.speaking:
                self._endpoint("" if self._overlap.protecting else text)
                if not self._overlap.checking:
                    return
                self._overlap.observe(pcm, text, self._detector.speech_s)
                if possible_ack(text, self._detector.speech_s):
                    return
            elif not self._overlap.checking or acknowledgement(text) or (self._overlap.faint and not text):
                self._overlap.checking = False
                return
        except Exception as error:
            self._mark("live_spotter_failed", error=type(error).__name__)
            self._preview_spotting = False
            if not self._overlap.checking and not self._overlap.protecting:
                return
        self._cut_reply()

    async def _open_preview(self, epoch: int) -> None:
        from .live_openai import SessionRefused

        async def receive(event: LiveEvent) -> None:
            if not self.on or self._on_epoch != epoch:
                return
            if event.kind == "closed":
                await self.turn_off("GPT-Live connection ended.")
            elif event.kind == "audio" and self._backend is backend:
                self._play_audio(event.data)
            elif (event.kind == "heard" and self._backend is backend and self._detector.speaking
                  and not self._preview_spotting):
                # Remote partials can only extend listening. They never authorize or reject a command.
                self._preview_words = (self._preview_words + event.text)[-96:]
                self._endpoint(self._preview_words)

        try:
            backend = self.providers["gpt-live"]()
            await backend.open("", (), receive)
        except Exception as error:
            self._mark("live_connect_failed", error=type(error).__name__)
            if self.on and self._on_epoch == epoch:
                reason = str(error) if isinstance(error, SessionRefused) else "Could not connect to GPT-Live."
                await self.turn_off(reason)
            return
        if not self.on or self._on_epoch != epoch:
            await self._quietly_close(backend)
            return
        self._backend = backend
        if self._detector.speaking:
            backend.interrupt_playback()
        self._say_state()
        if self._hands.screen_enabled() and self._hands.picture:
            while self.on and self._backend is backend:
                try:
                    await self._preview_picture(backend)
                except Exception as error:
                    self._mark("live_picture_failed", error=type(error).__name__)
                await asyncio.sleep(1)

    async def _preview_picture(self, backend) -> None:
        # Bind each capture to its original scope. Check it again when the video sender drains its queue.
        epoch = self._task_epoch
        allowed = self._hands.may_show if self._hands.running() else self._hands.may_show_idle

        def permitted() -> bool:
            return self.on and self._backend is backend and epoch == self._task_epoch and allowed()

        if permitted():
            jpeg = await self._hands.picture()
            if jpeg and permitted():
                await backend.frame(jpeg, permitted=permitted)

    async def turn_off(self, reason: str = "") -> None:
        self.on = False
        if self._preview_spotting or (self._turn is not None and self._turn.spotting):
            self._spotter = None  # an unfinished decoder may still be processing the first block
        self._preview_words = ""
        self._preview_spotting = False
        connection = self._connecting if self.provider == "gpt-live" else None
        for task in (self._input, self._connecting, self._waiting, self._keeper):
            if task is not None and task is not asyncio.current_task():
                task.cancel()
        self._input = self._connecting = self._waiting = self._keeper = None
        self._mark("live_turned_off", reason=reason[:120])
        self._frames = asyncio.Queue(maxsize=50)
        if self._new_detector is not None:
            self._detector = FloorDetector()  # discard prior PCM and VAD state across privacy boundaries
            self._detector_factory = self._new_detector
        self._on_epoch += 1
        self._turn = None
        self._lines.clear()  # what the user said goes with the switch: a later connection starts knowing nothing
        self._hands.release_soft_hold()  # the hold kept while the user spoke, whichever sentence took it
        epoch = self._on_epoch
        await self._close()
        if connection is not None and connection is not asyncio.current_task():
            await asyncio.gather(connection, return_exceptions=True)
        if epoch == self._on_epoch:
            self._say_state(reason)

    def forget(self) -> None:
        """A task ended: the user's earlier words go, so a later connection is not told them, and a reply to anything
        said until now acts on no later task."""
        self._overlap.reset()
        self._preview_words = ""
        if self.on:
            self._emit(Event("voice_cut"))
        self._lines.clear()
        self._task_epoch += 1

    def _say_state(self, reason: str = "") -> None:
        amount = self._preview_reserve if self.provider == "gpt-live" else self.spent_usd
        self._emit(Event("live_voice", {"voice_provider": self.provider, "on": self.on, "connected": self._backend is not None,
                                        "spent_usd": round(amount, 4), "reason": reason}))

    # --- input from the local activity detector and the screen ---------------------------------------
    async def listen(self, pcm16_16k: bytes) -> None:
        """Audio as it comes, speech or not: the local detector decides when the user speaks, holds the hands at
        once, and only then is anything connected or sent. Feed it in small pieces (20 ms) to stop fast."""
        if not self.on:
            return
        edges = self._detector.feed(pcm16_16k)
        if not edges and self._detector.speaking:
            await self.audio(pcm16_16k, speech_s=self._detector.speech_s)
            if self._turn is not None and not self._turn.spoken and self._clock() - self._speech_started > MAX_SPEECH_S:
                self._detector = type(self._detector)()  # a sentence this long ends here; the next one starts afresh
                await self.speech_end()
                return
        for edge in edges:
            if edge.kind == "start":
                await self.speech_start()
                await self.audio(edge.preroll, speech_s=self._detector.speech_s)
            elif edge.kind == "cancel":
                await self.speech_cancel()
            else:
                await self.speech_end()

    async def speech_cancel(self) -> None:
        """The detector takes a start back: it was a click or noise coming on, not speech. A sentence still on this
        machine is dropped and its hold let go; one the model already hears ends as any other."""
        turn = self._turn
        if not self.on or turn is None or turn.spoken:
            return
        if not turn.local:
            await self.speech_end()
            return
        if turn.spotting:
            turn.spotting = False
            await self._spot(turn, None)
        self._turn = None
        self._overlap.checking = False
        self._mark("live_speech_cancel", turn=turn.n)
        if turn.held:
            self._hands.release_soft_hold()

    def _cut_reply(self) -> None:
        self._overlap.reset()
        self._emit(Event("voice_cut"))
        interrupt = getattr(self._backend, "interrupt_playback", None)
        if interrupt is not None:
            interrupt()

    async def speech_start(self) -> None:
        if not self.on:
            return
        self._last_speech = self._speech_started = self._checked = self._clock()
        self._turns += 1
        self._turn = turn = _Turn(self._turns, task_epoch=self._task_epoch)
        turn.held = self._hands.soft_hold()  # first, before anything is connected or sent
        spotter = self._ready_spotter()
        if spotter is not None:
            self._overlap.start(self._clock(), self._pending[0].n if self._pending else None)
            turn.overlapped = self._overlap.checking
            if self._overlap.checking and self._pending:
                self._pending[0].playback_only = True
        if not self._overlap.checking:
            self._cut_reply()
        turn.started = self._speech_started
        self._take_picture(turn)
        if spotter is None and self._require_local:
            if self._spotter_factory is None:  # it failed to load: nothing goes to the cloud without it
                await self.turn_off(NO_COMMAND_MODEL)
                return
            # Still loading: this sentence stays here, unheard. It may have been "停": it keeps the task paused.
            self._turn.local = self._turn.withheld = self._turn.keep_hold = True
            self._mark("live_speech_start", turn=self._turn.n, held=self._turn.held, withheld=True)
            return
        if spotter is not None:
            try:
                spotter.begin()
                turn.local = turn.spotting = True
            except Exception as error:  # noqa: BLE001
                self._spot_failed(turn, error)
        self._mark("live_speech_start", turn=turn.n, held=turn.held)
        if await self._would_pass_cap():
            return
        if self._input is not None and turn.local and self._backend is None:
            # Opening the socket may take seconds. Keep detecting speech and handling local pauses.
            if self._connecting is None or self._connecting.done():
                self._connecting = asyncio.create_task(self._connect())
            return
        await self._connect()
        if self._turn is not turn:  # voice went off, or the sentence ended, while it connected
            return
        if self._backend is not None and not turn.local:
            await self._send(self._backend.speech_start)

    async def _spot(self, turn: _Turn, pcm: bytes | None) -> str | None:
        """Feeds the spotter (``None``: finish the sentence); its text, or None when it failed (then no spotting)."""
        try:
            if pcm is None:
                return self._spotter.finish()
            return await self._accept_audio(pcm, onset=turn.local and not turn.buffer)
        except Exception as error:  # noqa: BLE001
            self._spot_failed(turn, error)
            return None

    def _spot_failed(self, turn: _Turn, error: Exception) -> None:
        """The recognizer failed on this sentence: it may have been "停", so none of it goes to the cloud (a short
        command never leaves the computer) and its end keeps the task paused."""
        if self._overlap.checking:
            self._cut_reply()
        log.info("Local spotter failed: %s", type(error).__name__)
        self._mark("live_spotter_failed", turn=turn.n, error=type(error).__name__)
        turn.spotting = False
        turn.local = turn.withheld = turn.keep_hold = True
        turn.buffer = []

    async def _hand_over(self, turn: _Turn) -> None:
        """The sentence is no short command: the model gets it, from its first syllable."""
        turn.local = False
        buffer, turn.buffer = turn.buffer, []
        self._mark("live_handed_over", turn=turn.n)
        backend = self._backend
        if backend is None or not await self._send(backend.speech_start):
            return
        # Coalesce only what is already here. Later audio still streams as each 20 ms block arrives.
        if size := getattr(backend, "buffered_audio_bytes", None):
            pcm = b"".join(buffer)
            buffer = [pcm[i:i + size] for i in range(0, len(pcm), size)]
        for piece in buffer:
            if self._backend is not backend or not await self._send(backend.audio, piece):
                return
        await self._offer_picture(turn)

    async def _send(self, call: Callable[..., Awaitable[None]], *args) -> bool:
        """One send to the model; False when the connection failed. Then it is closed, and only that: a sentence
        still being said goes on here, unsent, and ends when the person stops, as one that got no reply. The local
        recognizer finishes it, so a holding word in it keeps the task paused. Never raises."""
        try:
            await call(*args)
            return True
        except Exception as error:  # noqa: BLE001 - a dead socket is said, never raised into the audio path
            log.warning("Cloud voice connection failed: %s", type(error).__name__)
            self._mark("live_send_failed", error=type(error).__name__)
            await self._close()
            self._say_state()
            return False

    async def audio(self, pcm16_16k: bytes, *, speech_s: float | None = None) -> None:
        turn = self._turn
        if not (self.on and turn is not None and not turn.spoken):
            return
        if turn.withheld:
            return
        was_local = turn.local
        text = ""
        if turn.spotting:
            text = await self._spot(turn, pcm16_16k)
            if text is None:  # the recognizer failed: withheld
                if self._backend is not None and not was_local:
                    await self._close()
                    self._say_state()
                return
            self._endpoint(text)
        if turn.local:
            turn.buffer.append(pcm16_16k)
            # Keep all samples for recognition, but padding cannot turn a local pause into a long sentence.
            turn.audio_s = speech_s if speech_s is not None else turn.audio_s + len(pcm16_16k) / 32000
            if self._overlap.checking and not possible_ack(text, turn.audio_s):
                self._cut_reply()
            han, words = len(_SYLLABLE.findall(text)), len(_WORD.findall(_SYLLABLE.sub(" ", text)))
            # Polite words may push a pause past the word limit. Only the final text can act on it.
            if turn.audio_s < COMMAND_MAX_S and (
                (han <= COMMAND_MAX_HAN and words <= COMMAND_MAX_WORDS) or command_of(text) in LOCAL_ACTS
            ):
                return
            if self._connecting is not None and not self._connecting.done():
                return  # held locally until connected, bounded by MAX_SPEECH_S
            await self._hand_over(turn)
            return
        if self._backend is None:
            return
        if self._clock() - self._checked >= 1.0:  # another bridge may have spent meanwhile
            self._checked = self._clock()
            if await self._would_pass_cap():
                return
        if await self._send(self._backend.audio, pcm16_16k):
            await self._offer_picture(turn)
            self._watch_send(turn, self._send_backlog_s())

    async def _would_pass_cap(self) -> bool:
        """Turns voice off when the next reply, judged by the last (twice it, to be safe), would pass the cap."""
        if self._ledger.hour() + 2 * self._ledger.last() < self._cap:
            return False
        log.warning("Cloud voice would pass its cap of $%.2f an hour", self._cap)
        await self.turn_off(CAPPED.format(cap=self._cap))
        return True

    async def speech_end(self) -> None:
        if not self.on or self._turn is None or self._turn.spoken:
            return
        self._endpoint("")
        self._last_speech = self._clock()
        turn = self._turn
        self._mark("live_speech_end", turn=turn.n)
        if turn.withheld:
            turn.spoken = True
            await self._turn_done()
            return
        handed = not turn.local  # the model has this sentence's audio already
        if turn.spotting:
            turn.spotting = False
            said = await self._spot(turn, None)
            if said is not None:
                if turn.overlapped and turn.local and acknowledgement(said):
                    # Never submit the audio or picture, grant a tool call or resume a task.
                    self._overlap.checking = False
                    if turn.picture is not None:
                        turn.picture.cancel()
                    turn.buffer.clear()
                    turn.spoken = turn.keep_hold = True
                    await self._turn_done(hold_note="Task paused. Say continue or press Resume.")
                    return
                if self._overlap.checking:
                    self._cut_reply()
                turn.keep_hold = sounds_like_a_hold(said)
                command = command_of(said) if turn.local else None
                if command is not None:
                    self._mark("live_local_heard", turn=turn.n, intent=command, acted=command in LOCAL_ACTS)
                if command in LOCAL_ACTS:
                    await self._local_command(turn, command, said)
                    return
        if turn.withheld:  # the recognizer failed as the sentence ended
            if handed:  # the model heard its start: that sentence is not left open for the next one to join
                await self._close()
                self._say_state()
            turn.spoken = True
            await self._turn_done()
            return
        if turn.local and self._connecting is not None and not self._connecting.done():
            turn.spoken = True
            self._waiting = asyncio.create_task(self._finish_after_open(turn, self._connecting))
            return
        await self._finish_speech(turn)

    async def _finish_after_open(self, turn: _Turn, opening: asyncio.Task) -> None:
        await asyncio.shield(opening)
        if self.on and self._turn is turn and turn.task_epoch == self._task_epoch:
            await self._finish_speech(turn)

    async def _finish_speech(self, turn: _Turn) -> None:
        if turn.local:
            await self._hand_over(turn)  # a failure here closes the connection: the turn ends below, with no reply
        await self._offer_picture(turn)  # taken by now, or this sentence goes without one: its end does not wait
        turn.spoken = True
        if self._backend is not None:
            # Owed a reply before it is asked for: a reply may come before speech_end returns. A failure closes the
            # connection, and with it the queue: the turn ends below, as one that got no reply.
            self._pending.append(turn)
            await self._send(self._backend.speech_end)
        if self._waiting is not None and self._waiting is not asyncio.current_task():
            self._waiting.cancel()
        self._waiting = asyncio.create_task(self._let_go_without_reply(turn))

    async def _local_command(self, turn: _Turn, command: str, said: str) -> None:
        """A short command heard on this machine: done here, as the model's call would be, and the turn ends."""
        turn.spoken = True
        done, note, _ = await self._apply(command, "", said)
        turn.intents.append(command)
        if done:
            turn.done.append(command)
        self._mark("live_intent", intent=command, turn=turn.n, done=done, text_len=0, heard_len=len(said), local=True)
        self._emit(Event("voice_intent", {"intent": command, "text": "", "heard": said, "done": done, "note": note}))
        await self._turn_done()  # its words stay here: not in the summary a later connection gets

    async def _let_go_without_reply(self, turn: _Turn) -> None:
        """No reply (no connection, or the model is silent): the turn ends, and its hold with it, after a while. The
        while counts from the model's word that it has the sentence; until then the turn waits as long as the sentence
        is still on its way (the model hears more of it, or some is still to be sent from here), up to ``REPLY_CAP_S``."""
        if self._backend is None:
            await asyncio.sleep(0)
        else:
            loop = asyncio.get_running_loop()
            start = loop.time()
            cap = start + max(REPLY_CAP_S, self._reply_timeout_s)
            while True:
                now = loop.time()
                if not turn.committed:
                    backlog = self._send_backlog_s()
                    if backlog > 0:
                        turn.progress = now
                    if getattr(self._backend, "reports_committed", False):
                        self._watch_send(turn, max(backlog, now - start))
                until = min(max(start, turn.committed or turn.progress) + self._reply_timeout_s, cap)
                if now >= until:
                    break
                await asyncio.sleep(min(until - now, 0.5))
        if self._turn is turn:
            self._mark("live_no_reply", turn=turn.n)
            if turn in self._pending:
                # A reply that never came would leave the queue one off for good: every later reply taken as the
                # one before it. The connection goes, and with it the queue; the next sentence opens a new one.
                await self._close()
                self._say_state()
            await self._turn_done()

    def _send_backlog_s(self) -> float:
        """Seconds of speech written to the connection here and not yet sent on: 0 when the backend cannot tell."""
        backlog = getattr(self._backend, "send_backlog_s", None)
        return backlog() if backlog is not None else 0.0

    def _watch_send(self, turn: _Turn, behind_s: float) -> None:
        """Speech ``SLOW_SEND_S`` behind on its way to the model: logged, and the bar says the line is slow (once)."""
        if turn.slow or behind_s <= SLOW_SEND_S or not self.on:
            return
        turn.slow = True
        self._mark("live_slow_send", turn=turn.n, behind_s=round(behind_s, 1))
        self._say_state(SLOW_NETWORK)

    def _take_picture(self, turn: _Turn) -> None:
        """At speech onset: the picture this sentence may carry, taken on this machine (nothing is sent here). Only
        when the session would let it go now, so no read is made for a sentence that could never carry one."""
        if self._hands.picture is None or not (self._hands.may_show() or self._hands.may_show_idle()):
            return

        async def take() -> bytes | None:
            try:
                return await self._hands.picture()
            except Exception as error:  # noqa: BLE001 - no picture is never a failed sentence
                self._mark("live_picture_failed", turn=turn.n, error=type(error).__name__)
                return None

        turn.picture_of_task = self._hands.may_show()
        turn.picture = asyncio.create_task(take())

    async def _offer_picture(self, turn: _Turn) -> None:
        """Sends the sentence's picture once it is taken, while the model has this sentence's audio and it goes on:
        never for a sentence kept on this machine (a short command), never after its end, at most once."""
        task = turn.picture
        if (task is None or not task.done() or turn.framed or turn.local or turn.withheld or turn.spoken
                or self._turn is not turn or self._backend is None):
            return
        turn.framed = True
        jpeg = None if task.cancelled() else task.result()
        # The switch it was taken under must still allow it: a picture of the whole screen never goes as the task's,
        # nor the task's window once the task ended.
        if not jpeg or not (self._hands.may_show() if turn.picture_of_task else self._hands.may_show_idle()):
            return
        sent_before = self._last_frame
        await self._send(self.frame, jpeg)
        if self._last_frame != sent_before:
            self._mark("live_picture", turn=turn.n, bytes=len(jpeg), task=self._hands.running())

    async def frame(self, jpeg: bytes) -> None:
        """Only a changed screen goes, only while connected (no connection is opened for a frame), and only while
        the session lets the screen be shown: a task runs and Private mode is off (``VoiceHands.may_show``), or no
        task runs and the user turned that on (``VoiceHands.may_show_idle``). Its only caller is ``_offer_picture``
        (one picture a sentence); it is not a way to stream the screen."""
        if not self.on or self._backend is None or not (self._hands.may_show() or self._hands.may_show_idle()):
            return
        accepts = getattr(self._backend, "accepts_frame", None)
        if accepts is not None and not accepts():
            return
        digest = hashlib.sha256(jpeg).digest()
        if digest == self._last_frame:
            return
        self._last_frame = digest
        await self._backend.frame(jpeg)

    async def note(self, text: str) -> None:
        if self.on and self._backend is not None and self.provider != "gpt-live":
            await self._backend.note(text)

    # --- the connection ----------------------------------------------------------------------------------
    async def _connect(self) -> None:
        async with self._lock:
            if self._backend is not None or not self.on:
                return
            backend = None
            epoch = self._on_epoch
            try:
                backend = self.providers[self.provider]() if self.providers else self._factory()
                bind_state = getattr(backend, "bind_task_state", None)
                if bind_state is not None:
                    bind_state(self._hands.running, self._hands.paused,
                               lambda: self._vague is not None and self._vague[1] == self._task_epoch)
                bind_progress = getattr(backend, "bind_progress", None)
                if bind_progress is not None:
                    bind_progress(self._hands.progress)
                await backend.open(INSTRUCTIONS, TOOLS, lambda event, source=backend: self._on_event(source, event))
                if self._on_epoch != epoch:  # turned off while it connected: it goes, told nothing
                    await self._quietly_close(backend)
                    return
                await backend.context(self._summary())
                if self._on_epoch != epoch:  # turned off while it was told what came before
                    await self._quietly_close(backend)
                    return
            except asyncio.CancelledError:
                if backend is not None:
                    await self._quietly_close(backend)
                raise
            except Exception as error:  # noqa: BLE001 - a failed connection is said, never raised
                log.warning("Cloud voice could not connect: %s", type(error).__name__)
                self._mark("live_connect_failed", error=type(error).__name__)
                if backend is not None:
                    await self._quietly_close(backend)
                if not self.on:
                    return
                self._emit(Event("live_voice", {"voice_provider": self.provider, "on": self.on, "connected": False, "spent_usd": round(self.spent_usd, 4),
                                                "reason": "Could not reach the cloud voice model"}))
                return
            self._backend = backend
            self._last_frame = b""
            self._mark("live_connected", backend=backend.name, summary_lines=len(self._lines))
            self._say_state()
            if self._idle is None or self._idle.done():
                self._idle = asyncio.create_task(self._close_when_idle())

    @staticmethod
    async def _quietly_close(backend: LiveBackend) -> None:
        try:
            await backend.close()
        except Exception as error:  # noqa: BLE001
            log.info("Cloud voice close failed: %s", type(error).__name__)

    async def _close(self) -> None:
        self._overlap.reset()
        backend, self._backend = self._backend, None
        if backend is not None:
            self._emit(Event("voice_cut"))
        self._pending.clear()  # replies still owed by that connection never come
        if backend is not None:
            await self._quietly_close(backend)
            self._mark("live_closed")
        if self._idle is not None and self._idle is not asyncio.current_task():
            self._idle.cancel()
        self._idle = None

    async def _keep_connected(self, epoch: int) -> None:
        """Voice on with a ``keep_open`` provider: its connection stays open, idle or not. One that drops after
        ``STEADY_S`` is reopened at once, one that fails or drops sooner after a growing wait (up to
        ``RECONNECT_MAX_S``); both only between sentences: a sentence being said opens its own. A connection near the
        server's session limit (the backend's ``renew_after_s``) is replaced while no sentence is open or owed."""
        loop = asyncio.get_running_loop()
        watched, opened, pinged, delay = None, 0.0, 0.0, 0.0
        while self.on and epoch == self._on_epoch:
            backend = self._backend
            if backend is not None:
                if backend is not watched:
                    watched, opened, pinged = backend, loop.time(), loop.time()
                idle = self._turn is None and not self._pending
                renew = getattr(backend, "renew_after_s", None)
                if renew is not None and loop.time() - opened >= renew and idle:
                    self._mark("live_renew", after_s=round(loop.time() - opened))
                    await self._close()
                    delay = 0.0
                    continue
                every = getattr(backend, "keep_alive_s", None)
                if every is not None and not idle:
                    pinged = loop.time()  # a sentence and its reply keep the session alive themselves
                elif every is not None and loop.time() - pinged >= every:
                    pinged = loop.time()
                    await self._send(backend.keep_alive)  # a failure closes it: reopened on the next tick
            else:
                if watched is not None:
                    steady = loop.time() - opened >= STEADY_S
                    delay = 0.0 if steady else min(max(1.0, 2 * delay), RECONNECT_MAX_S)
                    watched = None
                busy = self._turn is not None or (self._connecting is not None and not self._connecting.done())
                if not busy:
                    if delay:
                        await asyncio.sleep(delay)
                        if not (self.on and epoch == self._on_epoch) or self._backend is not None or self._turn is not None:
                            continue
                    self._mark("live_reconnect", after_s=delay)
                    await self._connect()
                    if self._backend is None:
                        delay = min(max(1.0, 2 * delay), RECONNECT_MAX_S)
                    continue
            await asyncio.sleep(KEEP_TICK_S)
        if not self.on and epoch == self._on_epoch and self._backend is not None:
            await self._close()  # voice went off without turn_off (the local recognizer failed to load)

    async def _close_when_idle(self) -> None:
        if self.provider in self.keep_open:
            return  # kept open while voice is on (``_keep_connected``)
        while self._backend is not None:
            left = self._idle_close_s - (self._clock() - self._last_speech)
            if left <= 0 and self._turn is None:  # no turn open: a reply that never came timed out already
                self._mark("live_idle_close")
                await self._close()
                self._say_state()
                return
            await asyncio.sleep(max(0.05, left))

    def _summary(self) -> str:
        """What a new connection is told: the task state and the user's own earlier words, from this machine."""
        lines = [f"Task: {self._hands.status()}"]
        if self._lines:
            lines.append("The user said earlier:")
            lines += list(self._lines)
        return "\n".join(lines)

    # --- what the model sends ---------------------------------------------------------------------------
    def _play_audio(self, data: bytes) -> None:
        data = self._overlap.playback(data[:len(data) // 2 * 2], self._clock())
        for start in range(0, len(data) - 1, 9600):
            pcm = data[start:start + 9600]
            self._emit(Event("voice_audio", {"pcm": base64.b64encode(pcm).decode("ascii")}))

    async def _on_event(self, source: LiveBackend, event: LiveEvent) -> None:
        if source is not self._backend:  # a connection that is closed or replaced: nothing it says counts
            if event.kind == "usage":
                await self._billed(event.usd)
            elif event.kind == "call":
                self._mark("live_intent_dropped", intent=event.name if event.name in INTENTS else "other",
                           why="from a closed connection")
            return
        match event.kind:
            case "audio":
                turn = self._pending[0] if self._pending else None
                if (self.on and turn is not None and turn.task_epoch == self._task_epoch
                        and (turn is self._turn or turn.n == self._overlap.reply)):
                    self._play_audio(event.data)
            case "heard":
                # A committed transcript cannot belong to speech still being checked locally.
                if getattr(source, "transcribes_committed_audio_only", False):
                    if not self._pending or self._pending[0] is not self._turn:
                        return
                # What the user says now is the sentence being spoken; once it ended, a transcript is the oldest
                # unanswered sentence's: a late one never joins the next sentence.
                speaking = self._turn if self._turn is not None and not self._turn.spoken else None
                turn = speaking or (self._pending[0] if self._pending else self._turn)
                if turn is not None and event.text.strip():
                    turn.heard.append(event.text.strip())
            case "progress":
                # The model heard more of a sentence ("hearing"), or has all of the oldest one sent ("committed"): the
                # wait for its reply counts from there (``_let_go_without_reply``).
                now = asyncio.get_running_loop().time()
                if event.text == "committed":
                    turn = next((t for t in self._pending if not t.committed), None)
                    if turn is not None:
                        turn.committed = now
                        self._mark("live_committed", turn=turn.n, slow=turn.slow)
                elif self._turn is not None:
                    self._turn.progress = now
            case "call":
                await self._call(event)
            case "turn_done":
                if not self._reported:  # the server said nothing of what this reply cost: count the most it may be
                    self._mark("live_usage_unreported")
                    await self._billed(UNREPORTED_REPLY_USD)
                self._reported = False
                if not self.on or not self._pending:
                    return  # no sentence is owed a reply: nothing of it ends a turn
                answered = self._pending.popleft()
                if answered is self._turn and answered.asking and getattr(source, "respond", None) is not None:
                    # The question is said in the next reply: the sentence is owed that one too, and waits for it.
                    answered.asking = False
                    self._pending.appendleft(answered)
                    if self._waiting is not None and self._waiting is not asyncio.current_task():
                        self._waiting.cancel()
                    self._waiting = asyncio.create_task(self._let_go_without_reply(answered))
                elif answered is self._turn:
                    await self._turn_done()
                else:
                    self._mark("live_reply_spoken_over", turn=answered.n)
            case "usage":
                await self._billed(event.usd)
            case "going_away" | "closed":
                self._mark("live_" + event.kind, reason=event.reason[:120])
                await self._close()
                self._say_state()

    async def _call(self, event: LiveEvent) -> None:
        # The reply in progress is the oldest unanswered sentence's. It may make one call: anything after that call's
        # tool result is the model answering itself, not the user. A reply to a sentence the user has since spoken over
        # may still hold the hands (stop, pause), never steer, resume or start.
        turn = self._pending[0] if self.on and self._pending else None
        name = event.name
        why = (DROPPED_NOT_SPOKEN if turn is None else "unknown call" if name not in INTENTS
               else OTHER_TASK if turn.task_epoch != self._task_epoch
               else SPOKEN_OVER if turn.playback_only
               else ONE_CALL if turn.called
               else SPOKEN_OVER if turn is not self._turn and name not in (STOP, PAUSE) else "")
        if turn is not None:
            turn.called = True
        if why:
            log.warning("Cloud voice dropped a %s call: %s", name if name in INTENTS else "tool", why)
            self._mark("live_intent_dropped", intent=name if name in INTENTS else "other", why=why)
            await self._answer(event, f"ignored: {why}")
            return
        heard = " ".join(turn.heard).strip()
        model_text = str(event.args.get("text") or "").strip() if name in TAKES_TEXT else ""
        question = which_one(heard) if name in TAKES_TEXT else None
        words = heard
        if question is not None:  # nothing is passed on: the user is asked which one, and a running task stays held
            done, note, submit = False, question, False
            turn.asking = turn.asked = turn.keep_hold = True
            self._vague = (turn.n, turn.task_epoch, heard)
        else:
            vague, self._vague = self._vague, None
            if name in TAKES_TEXT and vague is not None and vague[:2] == (turn.n - 1, turn.task_epoch) and heard:
                words = joined(vague[2], heard)  # the answer to the question goes on with what it answers
            done, note, submit = await self._apply(name, model_text, heard, words)
        turn.intents.append(name)
        if done:
            turn.done.append(name)
        self._mark("live_intent", intent=name, turn=turn.n, done=done, text_len=len(model_text), heard_len=len(heard),
                   **({"clarify": True} if question is not None else {}), **({"joined": True} if words != heard else {}))
        self._emit(Event("voice_intent", {"intent": name, "text": words if name in TAKES_TEXT else "", "heard": heard,
                                          "done": done, "note": note}))
        if name == START_TASK and done:
            self._emit(Event("voice_request", {"text": words, "heard": heard, "submit": submit}))
        if question is not None:
            await self._answer(event, CLARIFY.format(question=question), speak=True)
            return
        await self._answer(event, "started" if done and submit else f"not done: {note}" if not done else "shown to the user")

    async def _apply(self, name: str, model_text: str, heard: str, words: str = "") -> tuple[bool, str, bool]:
        """(done, note, submit): what voice did. The words of a task or instruction are ``words`` (``heard``, or the
        sentence it answers with it), never ``model_text``; the model's text is checked against ``heard``."""
        words = words or heard
        h = self._hands
        if name == STOP:
            if not h.running():
                return False, "no task is running", False
            await h.stop()
            return True, "", True
        if name == PAUSE:
            return (True, "", True) if h.pause() else (False, "nothing to pause", False)
        if name == RESUME:
            if not asks_to_go_on(heard):
                return False, NOT_CAUGHT, False
            return (True, "", True) if h.resume() else (False, "voice can only undo a pause it made", False)
        if not heard or too_short(words):
            return False, NOT_CAUGHT, False
        if name == STEER:
            if not h.running():
                return False, "no task is running: say it as a new task", False
            if not same_words(model_text, heard):
                return False, f"{NOT_CAUGHT}: say it again, or type it", False
            return (True, "", True) if await h.steer(words) else (False, STEER_NOT_TAKEN, False)
        if name == START_TASK:
            if h.running():
                return False, "a task is running: stop it first", False
            # Submitted as typed only when the model's words are the user's; else it waits in the box for Run.
            submit = same_words(model_text, heard)
            return True, "" if submit else "in the box: press Run if it is right", submit
        return False, "unknown", False

    async def _answer(self, event: LiveEvent, result: str, speak: bool = False) -> None:
        """The tool result. With ``speak``, a backend that can (``respond``) has the model say something after it, in a
        reply of its own that belongs to the same sentence (``_Turn.asking``): it can call nothing (``ONE_CALL``)."""
        if self._backend is None:
            return
        respond = getattr(self._backend, "respond", None) if speak else None
        if respond is None:
            await self._backend.tool_result(event.call_id, event.name, result)
            return
        await respond(event.call_id, event.name, result)

    async def _turn_done(self, hold_note: str = HELD_NOT_CAUGHT) -> None:
        turn = self._turn
        if turn is None or not turn.spoken:
            return
        self._turn = None
        if self._waiting is not None and self._waiting is not asyncio.current_task():
            self._waiting.cancel()
        if turn.heard and turn.task_epoch == self._task_epoch:  # an ended task's words are not told again
            self._lines.append(" ".join(turn.heard))
        if self._vague is not None and turn.n > self._vague[0]:
            self._vague = None  # only the sentence right after the question answers it
        if not turn.asked and turn.heard and not turn.intents and which_one(" ".join(turn.heard)):
            # vague, and the model asked on its own or said nothing: held all the same
            turn.asked = turn.keep_hold = True
            self._vague = (turn.n, turn.task_epoch, " ".join(turn.heard))
        if turn.task_epoch != self._task_epoch:  # said during a task that has ended: it holds nothing now
            self._hands.release_soft_hold()
        elif turn.held and not ({PAUSE, STOP} & set(turn.intents)):
            if turn.keep_hold and not turn.done and self._hands.pause():  # it may have been "停", misheard; or vague
                self._mark("live_kept_held", turn=turn.n)
                self._emit(Event("voice_intent", {"intent": PAUSE, "text": "", "heard": " ".join(turn.heard), "done": True,
                                                  "note": CLARIFY_HELD if turn.asked else hold_note}))
            else:
                self._hands.release_soft_hold()
        self._mark("live_turn_done", turn=turn.n, intents=turn.intents)

    async def _billed(self, usd: float) -> None:
        self._reported = True
        self.spent_usd += usd
        self._ledger.add(usd)
        hour = self._ledger.hour()
        self._mark("live_usage", usd=round(usd, 5), hour_usd=round(hour, 4))
        if hour >= self._cap and self.on:
            log.warning("Cloud voice reached its cap of $%.2f an hour", self._cap)
            await self.turn_off(CAPPED.format(cap=self._cap))
