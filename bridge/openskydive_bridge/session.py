"""Carries out the app's commands against one agent, one task at a time."""

import asyncio
import base64
import binascii
import inspect
import json
import logging
import sys
import time
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Awaitable, Callable, TypeVar
from uuid import uuid4

from .agent_port import AgentPort, OnEvent
from .arbiter import (VOICE, VOICE_HOLDS, VOICE_SOFT, Arbiter, new_instruction, pause_button, resume_button, stop, user_input, voice_pause,
                      voice_resume, voice_resume_after_hands, voice_soft_hold)
from .app_notes import with_app_notes
from .ask_first import EARLIER, AskFirst
from . import app_hide, app_switch, close_app, desktop_move, driver_patches, lost_words, mac_places, mac_player, named_here, open_first, saved_text, typed_close, window_pair, window_size
from .authorizer import YOU_MOVED, Authorizer
from .confirmation import PLAIN_ALLOW, Confirmations, question_for
from .driver import NO_TASK, Driver, Driving
from .driver_warm import CONNECT_S
from .foreground import BringsWindows, Foreground, Shower, while_wanted
from .given_password import also_kept_from_the_log, kept_from_the_log, without_passwords
from .gate import Decision, Gate
from .languages import language as picked_language
from .messages import Message
from .page_focus import PageFocus
from .preamble import private_preamble, with_preamble
from .hands import READY_TIMEOUT as HANDS_TIMEOUT
from .keys import READY_TIMEOUT
from .openjiuwen_shapes import AgentFailed, NothingSent
from .plan_access import PlanAccess
from .protocol import Command, Event, StepAnswer
from . import commands, instant as instant_mod, live_openai, voice_screen, weather
from .instant import CachedWindowBinding, InstantStep, InstantTiming, Target, TargetReader
from .aimed_agent import agent_for
from .instant_agent import InstantAgent, LeftToTheAgent, Reobserve
from .commands import brightness, timers
from .commands.again import asks_again
from .commands.media import Media
from .computer_appearance import Appearance
from .computer_brightness import Dimmer
from .computer_capture import Capture
from .computer_lock import LockScreen
from .commands.settings import Setting, requested as setting_requested
from .commands.sound import Level, NoSound, Sound
from .commands.websites import Page
from .computer_folders import FolderOpener, portable_name
from .local_agent import AskingAgent, BrowserAgent, CaptureAgent, CommandPreview, LocalAccess, LocalAgent, LockAgent, MacMusicAgent, MediaAgent, MusicDialog, PermissionAgent, SoundAgent, ThemeAgent
from .live_voice import ON_SCREEN, PRIVATE_REFUSAL, SAY_QUESTION, SAY_RESULT, LiveVoice, VoiceHands, now_said, said_by_user
from .redact import GIVEN
from .run_log import RunLog
from .timer_agent import TimerAgent
from .undo_agent import UndoAgent
from .undo_log import KEEP_S, UndoLog
from .undo_words import asks_undo
from .scope import OneApp, Scope
from .hands_off import POINTER_EVERY, HandsOff
from .task_outcome import TaskOutcome, reported_write_failure
from .textedit_save import TextEditSave
from .pointer import Box
from .run import CALL_ENDED, NOTHING_CHANGED, Run
from .runs_commands import Reader

SOUND_READ_TIMEOUT_S = 2.0
SETTING_READ_TIMEOUT_S = 5.0
_Found = TypeVar("_Found")
TARGET_READ_TIMEOUT_S = 2.0  # a busy Mac can take 0.6 s to name the window in front
TARGET_READ_WITHOUT_ESC_S = 0.3  # the same wait while the app has let go of Esc, and Esc Esc cannot stop the task
BRAIN_PRIVATE = Message("failed.privateMode")

log = logging.getLogger(__name__)

WATCH_EVERY = 0.25  # how often to look for your mouse and keyboard while the agent works

# The Linux driver may bring an app forward and use the real mouse and keyboard for its input, and its receipt does not say so.
APP_INPUT_TAKES_OVER = sys.platform.startswith("linux")
DEFAULT_MODE = "act"
RECAP = 'Earlier in this task you were asked: "{request}". It ended with: "{summary}".'
CARRY_ON = " Carry on from there.\n\n"
UNHEARD_MOST = 10  # turns of a task that the model gets a recap of at once: the newest ones
PAUSED_BY_USER = Message("paused.byButton")
DRIVING_OFF = Message("failed.notDriven")
NO_LIVE_VOICE = Message("voiceOff.notSetUp")
WAITS_FOR_SIGN_IN = Message("chatgpt.waitingMac" if sys.platform == "darwin" else "chatgpt.waiting")
RUNNING_REFUSAL = Message("voiceOff.taskRuns")
# The voices under the one voice rule (``live_voice``): they start, steer, hold and answer. GPT-Live-1.2 ("gpt-live")
# is the conversation preview and is none of them.
# The ones that may answer a question on screen: their transcript is checked against this computer's own recognizer,
# which is the only one that "asr-chat" has.
ANSWERING_EARS = ("qwen", "gemini", "openai", "openrouter")
EARS = (*ANSWERING_EARS, "asr-chat")
# The pause your hands made while voice held the task (you spoke, or said 停): yours, so voice cannot let it go.
YOU_MOVED_WHILE_VOICE = Message("paused.byHandsDuringVoice")
VOICE_STEER_WAIT_S = 3.0  # how long a spoken change waits for the app to send it on
VOICE_ANSWER_WAIT_S = 2.0  # how long a spoken answer waits for the overlay to answer the question with it


def _lost_question(sentence: str, task: list[str], paused: bool, waiting: list[str]) -> tuple[str, lost_words.Kinds]:
    """The question about a sentence, with no password in it, and the answers it has."""
    said = [*task, *waiting]
    task, waiting = ([without_passwords(words, said) for words in each if words.strip()] for each in (task, waiting))
    return (lost_words.question(without_passwords(sentence, said), task, paused, waiting),
            lost_words.kinds(task, paused, waiting))


def _voice_and_task_text(agent: AgentPort, request: str, asked_for: str) -> tuple[str, str]:
    """Only voice needs the original timer request to match a pending pause or stop."""
    if isinstance(agent, TimerAgent):
        return request, asked_for
    return asked_for, request


def _recap(command: Command) -> str:
    """What the app says the turn before this one asked for and how it ended; "" when it does not say."""
    request = command.fields.get("previous_request")
    summary = command.fields.get("previous_summary")
    if not isinstance(request, str) or not request.strip():
        return ""
    previous = now_said(request.strip())
    if timers.reminder(previous) or timers.lists_schedule(previous):
        return ""
    summary = summary.strip() if isinstance(summary, str) and summary.strip() else "no summary"
    return RECAP.format(request=request.strip(), summary=summary)


UI_PICTURES = "confirm_picture"  # the overlay shows a question's picture, and allows nothing without it


def _by_user(command: Command, last: str = "") -> list[str]:
    """The words of this request that the user typed or said for it, by the core's word; none of another agent's, nor of the
    ``last`` task, which a sentence said right after it starts with."""
    said = said_by_user(command.text, last) if command.fields.get("by_user") is True else None
    return [] if said is None else [said]


def _shows_pictures(command: Command) -> bool:
    ui = command.fields.get("ui")
    return isinstance(ui, list) and UI_PICTURES in ui


def _rename_page(name: str, chinese: bool) -> Page:
    title = Message("step.renameSelected", name=name)
    result = Message("done.renameSelected", name=name)
    if chinese:
        title, result = title.worded(f"将下载文件夹里选中的文件重命名为“{name}”"), result.worded(f"已重命名为“{name}”，保留原扩展名。")
    return Page(name, title, result, chinese)


def _recent_page(key: str, chinese: bool) -> Page:
    if key == "downloads":
        title, result = Message("step.showDownload"), Message("done.showDownload")
        if chinese:
            title, result = title.worded("显示最近下载的文件"), result.worded("正在显示最近下载的文件。")
    else:
        title, result = Message("step.showScreenshot"), Message("done.showScreenshot")
        if chinese:
            title, result = title.worded("显示最近的截图"), result.worded("正在显示最近的截图。")
    return Page(key, title, result, chinese)


def _language_name(command: Command) -> str | None:
    """The language the person picked as "My language" in Settings, as the preamble names it; None for Automatic."""
    picked = picked_language(command.fields.get("language"))
    return picked.name if picked is not None else None


def _ui_language_name(command: Command) -> str | None:
    """The interface's language, as the preamble names it; None where the core named none."""
    shown = picked_language(command.fields.get("ui_language"))
    return shown.name if shown is not None else None


def _with_notes(command: Command, text: str, scope: Scope) -> str:
    """The request with the notes of the apps it is for, from those the app sent with it."""
    notes = command.fields.get("notes", {})
    return with_app_notes(scope.notes_for(notes, text, command.fields.get("front_app", "")), text)


def _shown_when_refused(mode: str, run: Run) -> Callable[[str, str], None]:
    """How a step the gate refuses still reaches the user: as the plan, as guidance, or not at all."""
    if mode == "dry":
        return lambda title, code: run.planned(title)
    if mode == "guide":
        return run.guided
    return lambda title, code: None



DEVICE_FAILED = Message("voiceOff.noMicrophone")
# Windows asks desktop apps no question: the switch for all of them in Settings decides.
DEVICE_FAILED_WINDOWS = Message("voiceOff.noMicrophoneWindows")
PLATFORM = sys.platform


def _aloud(agent: AgentPort, answer: str, failure: str) -> str:
    """What cloud voice says of a run that is over: the answer, unless the agent has its own rule."""
    choose = getattr(agent, "aloud", None)
    return answer if choose is None else choose(answer, failure)


def device_failure(reason: object, denied: object) -> str:
    """What the panel says when the core's microphone or speaker stopped: the permission text only for a denial
    (or a core too old to say why), else the core's reason (echo cancellation that would not start, a device that
    went away), which the permission text used to hide."""
    if denied is True or not isinstance(reason, str) or not reason.strip():
        return DEVICE_FAILED_WINDOWS if PLATFORM == "win32" else DEVICE_FAILED
    text = " ".join(reason.split())[:240].rstrip(" .")
    text = reason.worded(text) if isinstance(reason, Message) else text
    return Message("voiceOff.deviceFailed", why=text)


@dataclass
class _Ahead:
    """A halting command that took effect as it was read, before its turn."""

    command: Command
    holds: int = 0  # how many holds it made (``Arbiter.epoch``)


def _nothing(_: Command) -> None:
    pass


STEP_OVER_S = 1.5  # how long closing a window waits for the step under way, before it cuts it as Pause does


@dataclass
class _Closing:
    """One window being closed on the user's words. What stops a task stops this too, until it is sent."""

    stopped: bool = False
    sent: bool = False
    over: bool = False  # the wait for it ended: a call still queued then is not sent
    task: asyncio.Task | None = None
    let_go: bool = False  # the sentence ended meanwhile: the speaking hold goes once the window is gone


async def _in_time(look: Callable[[], _Found]) -> _Found | None:
    """What the system says of a setting. None: it did not say, so the request is the model's."""
    try:
        return await asyncio.wait_for(asyncio.to_thread(look), SETTING_READ_TIMEOUT_S)
    except TimeoutError:
        return None


class Session:
    def __init__(
        self,
        agent: AgentPort,
        emit: Callable[[Event], None],
        confirm: bool = True,
        confirm_all: bool = False,
        keys_timeout: float = READY_TIMEOUT,
        hands_off: HandsOff | None = None,
        watch_every: float = WATCH_EVERY,
        screen: tuple[float, float] | None = None,
        desktop_bounds: Callable[[], Box | None] = lambda: None,
        driving: Driving | None = None,
        *,
        scope: Scope,
        foreground: Foreground | None = None,
        runs_commands: Reader | None = None,
        bar_in_front: Callable[[], bool] | None = None,
        show: Shower | None = None,
        hands_timeout: float = HANDS_TIMEOUT,
        on_app_gone: Callable[[], None] = lambda: None,
        on_run_ending: Callable[[], Callable[[], None]] = lambda: lambda: None,
        live_voice: Callable[[VoiceHands, Callable[[Event], None]], LiveVoice] | None = None,
        task_model: tuple[str, bool] | None = None,
        bar: bool = False,
        instant: bool = False,
        verify_saved_text: bool = False,
        instant_target: TargetReader | None = None,
        instant_focus: PageFocus | None = None,
        run_log_folder: Path | None = None,
        on_instant_timing: Callable[[InstantTiming], None] | None = None,
        plan_access: PlanAccess | None = None,
    ):
        self._agent = agent
        self._verify_saved_text = verify_saved_text
        # What is done as a command is read, whatever is still at work: a model call waits for its token.
        self._as_read = {} if plan_access is None else {"model_access": plan_access.given}
        if plan_access is not None:
            plan_access.on_wait = self._sign_in_waits
        self._task_model = task_model
        self._brain_stopped = False  # Private mode came on while this bridge's agent is a realtime brain
        self._scope = scope
        self._app_is_gone = False
        self._input_has_ended = False
        self._on_app_gone = on_app_gone
        self._on_run_ending = on_run_ending  # as a run is ended; what it returns is called once the agent has let go
        self._asked: tuple[str, str, str] | None = None  # the last question asked: (task, id, words)
        self._ui_language: str | None = None  # the interface's, as the last request or voice switch brought it
        self._emit = self._to_the_app(emit)
        self._confirm = confirm
        self._confirm_all = confirm_all
        self._keys_timeout = keys_timeout
        self._bar = bar  # whether the app's bar is over the screen, where a click could land on it
        self._hands_timeout = hands_timeout
        self._hands_off = hands_off
        self._pointer_watch = hands_off if isinstance(hands_off, HandsOff) and hands_off.sees_pointer else None
        self._watch_every = watch_every
        self._screen = screen
        self._desktop_bounds = desktop_bounds
        self._driving = driving
        self._foreground = foreground
        self._runs_commands = runs_commands  # which apps run their input as commands; None: not read (tests, --fake)
        self._bar_in_front = bar_in_front  # whether keys would go into the bar, where ``foreground`` is None
        self._show = show  # brings the app a task acts on forward in Act mode; None in the demo
        self._driver: Driver | None = None
        self._instant_agent: InstantAgent | UndoAgent | LocalAgent | None = None  # the newest run, if it asks no model
        self._mode = DEFAULT_MODE
        # The overlay's Background mode: Act in every way (gate, questions), except that the app a task acts on is not
        # brought forward and your mouse and keyboard never pause it: you go on using the computer while it works. Steps
        # that take over the real mouse and keyboard still ask first (the gate). Sent with start, drive and set_mode;
        # absent means Act.
        self._background = False
        # The current task's pause on your input (``hands_off``); in Background it counts only during a takeover step.
        self._task_hands_off: HandsOff | None = None
        self._conversations: dict[str, str] = {}
        self._confirmations = Confirmations()
        self._arbiter = Arbiter(confirming=lambda: self._confirmations.waiting)
        self._run: Run | None = None
        self._authorize: Authorizer | None = None
        self._worker: asyncio.Task | None = None
        self._ahead: list[_Ahead] = []  # halting commands that were read and wait for their turn (``arrived``)
        self._commands = {
            "start": self._start,
            "follow_up": self._follow_up,
            "stop": self._stop,
            "pause": self._pause,
            "resume": self._resume,
            "answer": self._answer,
            "set_mode": self._set_mode,
            "keys_ready": self._keys_ready,
            "model_access": self._model_access,
            "pointer_ready": self._pointer_ready,
            "hands_ready": self._hands_ready,
            "drive": self._drive_task,
            "step": self._step,
            "finish": self._finish,
            "set_live_voice": self._set_live_voice,
            "voice_pcm": self._voice_pcm,
            "voice_device_reopens": self._device_reopens,
            "voice_device_failed": self._device_failed,
            "voice_queue_cancel": self._voice_queue_cancel,
            "get_ready": self._get_ready,
            "voice_queue_wait": self._voice_queue_wait,
            "voice_sound": self._voice_sound,
            "voice_number_answer": self._voice_number_answer,
            "private_mode": self._private_mode,
        }
        # The overlay's switches for pictures to cloud voice (set_live_voice), off until it turns voice on with them.
        self._voice_screen = self._voice_screen_idle = False
        # The Settings switch "Approve confirmations by voice", given with the overlay's switch (on by default in Settings): off here until the overlay says it is on.
        self._voice_answers = False
        self._privacy_changes = 0
        self._desktop_start: int
        self._private = False  # Private mode chosen since this bridge started (its scope is still the one it started with)
        # The words of the last task, typed or said, once it ended by itself with its answer: a sentence said while it
        # ran may follow it (live_voice). "" after a stop, a failure, a driven task or a task that never began.
        self._last_request = ""
        self._asked_in: tuple[str, list[str]] = "", []  # the conversation asked in last, and its newest requests
        self._requests: list[str] = [""]  # the words of the newest task and of every change it took, typed or said
        self._asked_for = ""  # the words of the task being begun
        self._given: list[str] = []  # the same, where the core says that the user typed or said them
        self._first_task: str | None = None  # the task being begun, when it starts its conversation
        self._instant = instant and driving is not None and instant_target is not None
        self._desktop_timers = False
        self._timer_path: Path | None = None
        self._answers = instant
        self._lock_screen: LockScreen | None = None
        self._capture: Capture | None = None
        self._appearance: Appearance | None = None
        self._settings: Mapping[str, app_switch.Resolver] = {}
        self._dimmer: Dimmer | None = None
        self._mac_music = False
        self._player: Media | None = None
        self._hide: app_switch.Resolver | None = None
        self._size_window: app_switch.Resolver | None = None
        self._window_kind: str | None = None  # what last sized a window: a command here, or perhaps the model
        self._switch: app_switch.Resolver | None = None
        self._pair_windows: window_pair.Resolver | None = None
        self._rename: FolderOpener | None = None
        self._zip: FolderOpener | None = None
        self._create_folder: FolderOpener | None = None
        self._open_folder: FolderOpener | None = None
        self._mac_places: mac_places.Places | None = None
        self._downloads: FolderOpener | None = None
        self._open_page: Callable[[str], bool] | None = None
        self._weather: weather.Weather | None = None
        self._output: Callable[[], Sound] | None = None
        self._instant_target = instant_target
        self._instant_focus = instant_focus
        self._run_log_folder = run_log_folder
        self._on_instant_timing = on_instant_timing
        self._instant_cache: CachedWindowBinding | None = None
        self._undo = UndoLog()  # what the last request typed over
        self._undo_until: asyncio.TimerHandle | None = None  # when that is forgotten, once the request has ended
        # The recaps of the turns that the planner has not seen, for each task whose last turn is one of them.
        self._unheard: dict[str, deque[str]] = {}
        self._last_without_model: str | None = None  # the task whose last turn ran without the model
        self._last_answered: str | None = None  # the task whose last turn was an answer of the bridge's own
        self._repeatable: str | None = None  # the words of the last request, if "again" may say them once more
        self._came_with = ("", "")  # the last follow-up's task and the recap that came with it
        self._voice_steers: list[tuple[str, str, asyncio.Future]] = []  # spoken changes that voice waits for
        self._spoken_changes: list[tuple[str, str]] = []  # those handed to the app and not yet sent on, also after that wait
        self._closing: _Closing | None = None  # the window being closed on the user's spoken words
        self._called_off = 0
        self._own_calls = asyncio.Lock()  # one call at a time to the driver this session shares with driven tasks
        self._own_call: asyncio.Future | None = None
        self._own_ready: asyncio.Task[bool] | None = None  # that driver, started before the first call to it
        self.live: LiveVoice | None = live_voice(self._voice_hands(), emit) if live_voice is not None else None

    def arrived(self, command: Command) -> None:
        """A command was read; ``handle`` gets it once those before it are done, which can take seconds. What halts the
        task works now: no next step, and the call under way is cut. ``handle`` does the rest in its turn.

        Only the task that runs now and that the command names is halted. The commands before this one do not undo it:
        a yes given before a pause is void as ever (Authorizer), and see ``_resume``, ``_step`` and ``_private_mode``."""
        for name in ("text", "previous_request"):  # before anything can log them
            if isinstance(words := command.fields.get(name), str):
                GIVEN.add(kept_from_the_log(words))
                GIVEN.add_beside(also_kept_from_the_log(words))
        self._as_read.get(command.type, _nothing)(command)
        halts = command.type in ("stop", "pause") or (command.type == "private_mode" and command.on)
        if not halts:
            return
        self._stop_closing()
        before = self._arbiter.epoch
        self._ahead.append(ahead := _Ahead(command))
        try:
            if command.type == "private_mode":
                self._private = True
                self._stop_scrolling_for_privacy(True)
                if self._authorize is not None and self._authorize.ask_first is not None:
                    self._authorize.ask_first.private = True
                    if self._driver is not None:
                        self._authorize.ask_first.without_model()
                if self._brain_must_stop():
                    self._arbiter.signal(stop())
            elif self._running() and self._run.task == command.task:
                if command.type == "stop":
                    self._arbiter.signal(stop())
                else:
                    self._pause_by_button()
        finally:  # also when telling others of it fails: a step sent before it must still count as sent before it
            ahead.holds = self._arbiter.epoch - before

    async def handle(self, command: Command) -> None:
        self._ahead = [ahead for ahead in self._ahead if ahead.command is not command]
        self._ui_language = _ui_language_name(command) or self._ui_language
        await self._commands[command.type](command)

    def _to_the_app(self, emit: Callable[[Event], None]) -> Callable[[Event], None]:
        """``emit``, for as long as the app reads what it writes.

        When writing fails the app is gone (ended by force, say): the current run is stopped there and then, before
        its agent can make another call, and nothing more is written. Raising instead would reach code that is
        handling the stop itself, and turn the cancellation into an error the agent takes as one failed call.
        No run begins after that either (``_begin``)."""

        def send(event: Event) -> None:
            if self._app_is_gone:
                return
            if event.type == "confirm":  # the question on screen now, which voice may be told of (``_open_question``)
                self._asked = (event.fields.get("task", ""), event.fields.get("id", ""), event.fields.get("question", ""))
            try:
                emit(event)
            except OSError as error:
                self._app_is_gone = True
                log.warning("The app no longer reads the bridge (%s): stopping the task", type(error).__name__)
                self._app_gone()
                return
            if event.type == "confirm" and self.live is not None:
                read_out = SAY_QUESTION + ("" if self._voice_answers else ON_SCREEN)
                asked = self._asked[2]
                aloud = asked.aloud if isinstance(asked, Message) else asked
                spoken = self._ui_language and self._ui_language.removeprefix("Simplified ")
                self.live.say(read_out, aloud, self._asked_for, self._confirmations.pending(self._asked[1]), spoken)

        return send

    def input_ended(self) -> None:
        """Called from any thread once the app sends nothing more: a request that waits for a run to end does not begin."""
        self._input_has_ended = True

    @property
    def _nobody_sees_it(self) -> bool:
        return self._app_is_gone or self._input_has_ended

    def _app_gone(self) -> None:
        self._stop_closing()
        if self._run is not None and not self._run.ended:
            self._arbiter.signal(stop())
        if self._worker is not None:
            self._worker.cancel()
        self._on_app_gone()

    async def close(self) -> None:
        """Stop whatever is running; call when the app goes away.

        The app may be gone already (ended by force): then telling it fails, and the run is stopped all the same.
        """
        try:
            await self._halt()
        except OSError as error:
            log.info("Stopped the task; the app could not be told (%s)", type(error).__name__)
        self._forget_typing()
        if self.live is not None:
            try:
                await self.live.turn_off(why="bridge_closing")
            except OSError as error:
                log.info("Turned cloud voice off; the app could not be told (%s)", type(error).__name__)
        if self._driver is not None:
            await self._driver.close()
        if self._instant_agent is not None:
            await self._instant_agent.close()

    def _outcome(self, text: str) -> TaskOutcome | None:
        if self._mode != "act" or sys.platform not in ("darwin", "win32"):
            return None
        app = self._scope.name if isinstance(self._scope, OneApp) else None
        # The checks of the result parse macOS accessibility roles and Calculator's two-line display.
        return TaskOutcome(text, app, results=sys.platform == "darwin")

    def _take_mode(self, command: Command) -> None:
        self._mode = command.mode
        self._background = command.fields.get("background") is True

    async def _start(self, command: Command) -> None:
        self._take_mode(command)
        self._conversations[command.task] = uuid4().hex
        self._first_task = command.task
        if not await self._done_here(command):
            await self._ask(command, command.text)

    async def _done_here(self, command: Command) -> bool:
        """Whether the request runs without the model; "again" can then say its words once more, unless it took something back:
        after that, "again" can mean either of the two."""
        done = await self._without_model(command)
        took_back = isinstance(self._instant_agent, UndoAgent) or window_size.requested(command.text) == "back"
        self._repeatable = command.text if done and not took_back else None
        return done

    def _said_again(self, command: Command) -> Command:
        if self._repeatable is None or self._follows_the_model(command) or not asks_again(command.text):
            return command
        return replace(command, fields={**command.fields, "text": self._repeatable})

    def _with_words_before(self, command: Command) -> Command:
        """With the words that an "again" before this request stood for, by which the recap tells what no model may hear."""
        previous = command.fields.get("previous_request")
        if not isinstance(previous, str) or not asks_again(previous):
            return command
        return replace(command, fields={**command.fields, "previous_request": self._repeatable or ""})

    async def _without_model(self, command: Command) -> bool:
        if await self._local_request(command):
            return True
        if self._brain_stopped or self._private or command.fields.get("early") is True:
            return False
        for attempt in (self._answered, self._sound_changed, self._website, self._folder, self._new_folder, self._move_files, self._zip_selected, self._rename_selected, self._playback, self._theme, self._screenshot, self._lock_requested, self._setting, self._brightness, self._window_size, self._window_pair, self._switch_app, self._typed_close):
            if await attempt(command):
                return True
        if not self._instant:
            return False
        started_at = time.perf_counter()
        planned = await self._instant_step(command)
        if planned is None:
            return False
        step, lookup_ms, build_ms = planned
        await self._run_instant(command, step, started_at=started_at, target_lookup_ms=lookup_ms, build_step_ms=build_ms)
        return True

    async def _local_request(self, command: Command) -> bool:
        if await self._undone(command):
            return True
        return self._desktop_timers and await self._schedule(command, self._timer_path)

    def use_timers(self, path: Path | None) -> None:
        """Reserve reminder requests locally even when the desktop has no usable schedule path."""
        self._desktop_timers = True
        self._timer_path = path

    async def _schedule(self, command: Command, path: Path | None) -> bool:
        words = now_said(command.text.strip())
        request = timers.parse(words) if self._answers else None
        if request is None and not timers.reminder(words):
            return False
        if not self._answers or command.fields.get("early") is True:
            self._emit(Event("failed", {"task": command.task, "reason": Message("done.interrupted"), "detail": NOTHING_CHANGED}))
            return True

        chinese = instant_mod.answer_in_chinese(command.text, _language_name(command))
        agent = TimerAgent(path, request, chinese, self._preview(), lambda: self._timer_epoch(agent), self._confirm_schedule)
        self._last_without_model, self._last_answered = command.task, None
        await self._run_local(command, agent)
        return True

    def _timer_epoch(self, agent: TimerAgent) -> int | None:
        wanted = self._instant_agent is agent and self._running() and self._arbiter.free and not self._nobody_sees_it
        return self._arbiter.epoch if wanted else None

    async def _confirm_schedule(self, title: Message) -> bool:
        if not self._confirm_all:
            return True
        return await self._confirm_local(title)

    async def _confirm_local(self, title: Message) -> bool:
        request_id, answer = self._confirmations.open()
        self._run.say("confirm", id=request_id, question=question_for(title), allow=PLAIN_ALLOW)
        return await answer

    async def _answered(self, command: Command) -> bool:
        if not self._answers:
            return False
        after_model = self._follows_the_model(command)
        language = _language_name(command)

        def answer() -> Message | None:
            return instant_mod.answer(command.text, language, datetime.now, after_the_model=after_model)

        first = answer()
        if first is None:
            return await self._forecast(command, language)

        async def deliver() -> Message:
            await self._arbiter.admit()
            return answer() or instant_mod.unavailable_answer(first, command.text, language)

        self._last_without_model = self._last_answered = command.task
        await self._run_local(command, LocalAgent(deliver))
        return True

    def use_lock(self, lock: LockScreen | None) -> None:
        if self._answers:
            self._lock_screen = lock

    async def _lock_requested(self, command: Command) -> bool:
        if self._background or self._lock_screen is None or not self._local_change_allowed() or self._follows_the_model(command):
            return False
        chinese = instant_mod.lock_request(command.text, _language_name(command))
        if chinese is None:
            return False
        self._last_without_model, self._last_answered = command.task, None
        await self._run_local(command, LockAgent(self._lock_screen, self._desktop_epoch, self._preview(), chinese))
        return True

    def use_capture(self, capture: Capture | None) -> None:
        if self._answers:
            self._capture = capture

    async def _screenshot(self, command: Command) -> bool:
        if self._capture is None or not self._local_change_allowed() or self._follows_the_model(command):
            return False
        if not instant_mod.wants_screenshot(command.text):
            return False
        chinese = instant_mod.answer_in_chinese(command.text, _language_name(command))
        self._last_without_model, self._last_answered = command.task, None
        await self._run_local(command, CaptureAgent(self._capture, self._local_access(command), self._preview(), chinese))
        return True

    def use_appearance(self, change: Appearance | None) -> None:
        if self._answers:
            self._appearance = change

    async def _theme(self, command: Command) -> bool:
        if self._appearance is None or not self._local_change_allowed() or self._follows_the_model(command):
            return False
        request = instant_mod.theme_request(command.text, _language_name(command))
        if request is None:
            return False
        self._last_without_model, self._last_answered = command.task, None
        agent = ThemeAgent(*request, self._appearance, self._local_access(command), self._preview(),
                           self._confirm_local, self._after_theme_dialog)
        await self._run_local(command, agent)
        return True

    def use_settings(self, settings: Mapping[str, app_switch.Resolver]) -> None:
        if self._answers:
            self._settings = settings

    def _asked_setting(self, command: Command) -> Setting | None:
        if not self._settings or not self._remote_request_allowed(command):
            return None
        setting = setting_requested((instant_mod.whole_command(command.text) or "").casefold())
        return setting if setting is not None and setting.key in self._settings else None

    async def _setting(self, command: Command) -> bool:
        if (setting := self._asked_setting(command)) is None:
            return False
        change = await _in_time(partial(self._settings[setting.key], setting.key)) if self._mode == "act" else None
        if change is None and self._mode == "act":
            return False
        chinese = instant_mod.answer_in_chinese(command.text, _language_name(command))
        page = Page(setting.key, setting.title.spoken(chinese), setting.result.spoken(chinese), chinese)
        make = partial(BrowserAgent, page)
        if setting.question is not None:
            make = partial(AskingAgent, setting.question.spoken(chinese), self._confirm_local, page)
        return await self._send_through(make, command, lambda _, allowed: change is not None and change(allowed))

    def use_dimmer(self, dimmer: Dimmer | None) -> None:
        if self._answers:
            self._dimmer = dimmer

    async def _brightness(self, command: Command) -> bool:
        if self._dimmer is None or not self._remote_request_allowed(command):
            return False
        wish = instant_mod.brightness_wish(command.text)
        if wish is None:
            return False
        dimming = await _in_time(partial(self._dimmer, wish)) if self._mode == "act" else None
        if dimming is None and self._mode == "act":
            return False
        chinese = instant_mod.answer_in_chinese(command.text, _language_name(command))
        title = brightness.title(wish).spoken(chinese)
        result = title if dimming is None else brightness.result(dimming.percent).spoken(chinese)
        page = Page("brightness", title, result, chinese)
        return await self._send_destination(command, page, lambda _, allowed: dimming is not None and dimming.change(allowed))

    def _local_access(self, command: Command) -> LocalAccess:
        return LocalAccess(self._desktop_epoch, partial(self._hand_over, command), getattr(self._agent, "steer", None),
                           getattr(self._agent, "hold_changed", None))

    def _bind_permission(self, agent: AgentPort) -> None:
        if isinstance(agent, PermissionAgent):
            agent.bind(self._desktop_start)

    async def _after_theme_dialog(self, epoch: int) -> int:
        # A click in the macOS prompt can pause Act. Resume covers just that one pause.
        if self._arbiter.held_by_hands_alone and self._arbiter.epoch + self._privacy_changes == epoch + 1:
            await self._arbiter.admit()
            return epoch + 1
        return epoch

    def use_media(self, player: Media | None) -> None:
        if self._answers:
            self._player = player

    def use_mac_music(self, platform: str) -> None:
        self._mac_music = self._answers and platform == "darwin"

    async def _playback(self, command: Command) -> bool:
        if not self._local_change_allowed() or self._follows_the_model(command):
            return False
        request = instant_mod.media_request(command.text, _language_name(command))
        if request is None:
            return False
        if self._mac_music and mac_player.addresses_music(instant_mod.whole_command(command.text) or ""):
            dialog = MusicDialog(self._confirm_local, self._after_theme_dialog)
            agent = MacMusicAgent(request, self._local_access(command), self._preview(), dialog)
        elif self._player is not None:
            agent = MediaAgent(request, self._player, self._desktop_epoch, self._preview())
        else:
            return False
        self._last_without_model, self._last_answered = command.task, None
        await self._run_local(command, agent)
        return True

    def _desktop_epoch(self) -> int | None:
        return self._arbiter.epoch + self._privacy_changes if self._local_change_allowed() and self._arbiter.free else None

    def use_browser(self, opener: Callable[[str], bool]) -> None:
        if self._answers:
            self._open_page = opener

    async def _website(self, command: Command) -> bool:
        if self._open_page is None or not self._remote_request_allowed(command):
            return False
        page = instant_mod.website(command.text, _language_name(command))
        if page is None:
            return False
        self._last_without_model, self._last_answered = command.task, None
        await self._run_local(command, BrowserAgent(page, self._open_page, self._local_change_allowed, self._preview()))
        return True

    def _preview(self) -> CommandPreview:
        return CommandPreview(self._mode, self._arbiter.admit)

    def use_weather(self, service: weather.Weather | None) -> None:
        self._weather = service

    def _remote_request_allowed(self, command: Command) -> bool:
        return not self._background and self._local_change_allowed() and not self._follows_the_model(command)

    async def _forecast(self, command: Command, language: str | None) -> bool:
        service = self._weather
        if service is None or not self._remote_request_allowed(command):
            return False
        city = weather.asked(instant_mod.whole_command(command.text) or "")
        if city is None:
            return False
        chinese = instant_mod.answer_in_chinese(command.text, language)
        mode = self._mode

        async def deliver() -> Message:
            await self._arbiter.admit()
            if not self._local_change_allowed() or service is not self._weather:
                return Message("done.interrupted")
            if mode != "act":
                return weather.preview(city, chinese)
            return await service.report(city, chinese)

        self._last_without_model = self._last_answered = command.task
        await self._run_local(command, LocalAgent(deliver))
        return True

    def use_hide(self, resolve: app_switch.Resolver | None) -> None:
        if self._answers:
            self._hide = resolve

    def use_window_size(self, resolve: app_switch.Resolver | None) -> None:
        if self._answers:
            self._size_window = resolve

    async def _may_show_a_video(self, command: Command) -> bool:
        """A browser's window is full screen too while its video is, and the video stays over the page when only the window leaves."""
        try:
            target = await self._read_window(command)
        except Exception:  # noqa: BLE001 - an unread window may be a browser
            return True
        return target is None or window_size.shows_web_pages(target.app, target.program)

    async def _window_size(self, command: Command) -> bool:
        if not self._size_window or not self._remote_request_allowed(command):
            return False
        kind = window_size.asked(command.text, self._window_kind)
        if not kind or kind == "leaveFullScreen" and await self._may_show_a_video(command):
            return False
        chinese = instant_mod.answer_in_chinese(command.text, _language_name(command))
        for page in window_size.pages(kind, chinese):
            if await self._run_app_command(command, page, self._size_window):
                self._window_kind = self._window_kind if kind == "next" else kind
                return True
        return False

    def use_window_pair(self, resolve: window_pair.Resolver | None) -> None:
        if self._answers:
            self._pair_windows = resolve

    async def _window_pair(self, command: Command) -> bool:
        resolve = self._pair_windows
        if resolve is None or not self._remote_request_allowed(command):
            return False
        pair = window_pair.requested(command.text)
        if not pair:
            return False
        page = window_pair.page(pair, instant_mod.answer_in_chinese(command.text, _language_name(command)))
        return await self._run_app_command(command, page, lambda _: resolve(pair))

    def use_switch(self, resolve: app_switch.Resolver | None) -> None:
        if self._answers:
            self._switch = resolve

    def _close_epoch(self) -> int | None:
        if self._mode != "act" or self._background:
            return None
        return self._desktop_epoch()

    async def _typed_close(self, command: Command) -> bool:
        if not self._answers or PLATFORM not in ("darwin", "win32") or self._driving is None:
            return False
        name = typed_close.requested(command.text)
        if not name or not self._remote_request_allowed(command) or instant_mod.match(command.text) is not None:
            return False
        chinese = instant_mod.answer_in_chinese(command.text, _language_name(command))
        access = replace(self._local_access(command), epoch=self._close_epoch)
        agent = typed_close.TypedClose(name, chinese, access, self._preview(), self._ask_driver,
                                       self._gate_lets_close)
        self._last_without_model, self._last_answered = command.task, None
        await self._run_local(command, agent)
        return True

    async def _switch_app(self, command: Command) -> bool:
        if not self._remote_request_allowed(command):
            return False
        if self._switch and (name := app_switch.switch_name(command.text)):
            resolve = self._switch
            title, result = Message("step.switchApp", app=name), Message("done.switchedApp", app=name)
            heading, summary = f"切换到“{name}”", f"已切换到“{name}”。"
        elif self._hide and (name := app_hide.requested(command.text)):
            resolve = self._hide
            title, result = Message("step.hideApp", app=name), Message("done.hiddenApp", app=name)
            heading, summary = f"隐藏“{name}”", f"已隐藏“{name}”。"
        else:
            return False
        chinese = instant_mod.answer_in_chinese(command.text, _language_name(command))
        if chinese:
            title, result = title.worded(heading), result.worded(summary)
        return await self._run_app_command(command, Page(name, title, result, chinese), resolve)

    async def _run_app_command(self, command: Command, destination: Page, resolve: app_switch.Resolver) -> bool:
        apply = await asyncio.to_thread(resolve, destination.address) if self._mode == "act" else None
        if apply is None and self._mode == "act":
            return False
        return await self._send_destination(command, destination, lambda _, allowed: apply is not None and apply(allowed))

    def use_folders(self, opener: FolderOpener | None) -> None:
        if self._answers:
            self._open_folder = opener

    def use_mac_places(self, places: mac_places.Places | None) -> None:
        if self._answers:
            self._mac_places = places

    def use_rename(self, rename: FolderOpener | None) -> None:
        if self._answers:
            self._rename = rename

    def use_zip(self, pack: FolderOpener | None) -> None:
        if self._answers:
            self._zip = pack

    def use_create_folder(self, create: FolderOpener | None) -> None:
        if self._answers:
            self._create_folder = create

    def use_downloads(self, reveal: FolderOpener | None) -> None:
        if self._answers:
            self._downloads = reveal

    async def _new_folder(self, command: Command) -> bool:
        if self._create_folder is None or not self._remote_request_allowed(command):
            return False
        name = open_first.new_folder(command.text)
        if not name or not portable_name(name):
            return False
        chinese = instant_mod.answer_in_chinese(command.text, _language_name(command))
        title = Message("step.createFolder", name=name)
        result = Message("done.folderCreated", name=name)
        if chinese:
            title, result = title.worded(f"在下载文件夹里新建“{name}”"), result.worded(f"已在下载文件夹里新建“{name}”。")
        return await self._send_destination(command, Page(name, title, result, chinese), self._create_folder)

    async def _move_files(self, command: Command) -> bool:
        if PLATFORM != "win32" or not self._answers or not self._remote_request_allowed(command):
            return False
        if not (batch := desktop_move.parse(command.text)):
            return False
        folder, names = batch
        chinese = instant_mod.answer_in_chinese(command.text, _language_name(command))
        title = Message("step.moveFiles", name=folder, files=", ".join(names))
        result = Message("done.movedFiles", name=folder)
        if chinese:
            title = title.worded(f"在桌面新建文件夹“{folder}”并移入{'、'.join(names)}")
            result = result.worded(f"文件已移入桌面文件夹“{folder}”。")
        page = Page(folder, title, result, chinese)

        async def confirm_move(question: Message) -> bool:
            # Skipping this one step leaves the entire request undone, including for MCP callers.
            if not await self._confirm_local(question):
                raise NothingSent(Message("done.skipped", title=title))
            if self._desktop_epoch() != self._desktop_start:
                raise NothingSent(Message("done.interrupted"))
            return True

        make = partial(AskingAgent, title, confirm_move, page)
        return await self._send_through(make, command, partial(desktop_move.move, names))

    async def _rename_selected(self, command: Command) -> bool:
        if self._rename is None or not self._remote_request_allowed(command):
            return False
        name = open_first.selected_name(command.text)
        if not name or not portable_name(name):
            return False
        chinese = instant_mod.answer_in_chinese(command.text, _language_name(command))
        return await self._send_destination(command, _rename_page(name, chinese), self._rename)

    async def _zip_selected(self, command: Command) -> bool:
        if self._zip is None or not self._remote_request_allowed(command) or not open_first.zip_selected(command.text):
            return False
        chinese = instant_mod.answer_in_chinese(command.text, _language_name(command))
        title, result = Message("step.zipSelected"), Message("done.zipSelected")
        if chinese:
            title, result = title.worded("压缩下载文件夹里选中的文件"), result.worded("已在下载文件夹中创建 ZIP 文件。")
        return await self._send_destination(command, Page("downloads", title, result, chinese), self._zip)

    async def _folder(self, command: Command) -> bool:
        if not self._remote_request_allowed(command):
            return False
        chinese = instant_mod.answer_in_chinese(command.text, _language_name(command))
        if self._downloads is not None and (recent := open_first.recent_item(command.text)):
            return await self._send_destination(command, _recent_page(recent, chinese), self._downloads)
        if await self._mac_place(command, chinese):
            return True
        opener = self._open_folder
        if opener is None:
            return False
        key = open_first.known_folder(command.text)
        if key is None:
            return False
        place = open_first.PLACES[key]
        label = Message(f"folder.{key}")
        title = Message("step.openFolder", folder=label)
        result = Message("done.folderOpened", folder=label)
        if chinese:
            title, result = title.worded(f"打开{place.chinese}"), result.worded(f"正在打开{place.chinese}。")
        return await self._send_destination(command, Page(key, title, result, chinese), opener)

    async def _mac_place(self, command: Command, chinese: bool) -> bool:
        """macOS: a folder or Settings page by its name (``mac_places``). When the model gets the request after all, that
        turn counts as the model's."""
        if self._mac_places is None or self._driving is None:
            return False
        key = mac_places.asked(command.text, first=self._first_task == command.task)
        if key is None:
            return False

        def noted(note: str) -> mac_places.Hand:
            async def hand_over(conversation_id: str, on_event: OnEvent, authorize: Authorizer) -> str:
                self._last_without_model = None  # a later request follows the model
                return await self._hand_over(command, conversation_id, on_event, authorize, note)

            return hand_over

        access = replace(self._local_access(command), hand_over=noted(""))
        read = partial(self._ask_driver, at_send=True)
        agent = mac_places.PlaceAgent(key, chinese, access, self._preview(), self._mac_places, read, noted)
        self._last_without_model, self._last_answered = command.task, None
        await self._run_local(command, agent)
        return True

    async def _send_destination(self, command: Command, destination: Page, opener: FolderOpener) -> bool:
        return await self._send_through(partial(BrowserAgent, destination), command, opener)

    async def _send_through(self, make: Callable[[Callable[[str], bool], Callable[[], bool], CommandPreview], BrowserAgent], command: Command,
                            opener: FolderOpener) -> bool:
        epoch: int | None = None

        def grant() -> bool:
            nonlocal epoch
            epoch = self._desktop_epoch()
            return epoch == self._desktop_start

        def allowed() -> bool:
            return self._instant_agent is agent and self._running() and self._desktop_epoch() == epoch

        agent = make(lambda name: opener(name, allowed), grant, self._preview())
        self._last_without_model, self._last_answered = command.task, None
        await self._run_local(command, agent)
        return True

    def use_output(self, output: Callable[[], Sound] | None) -> None:
        if self._answers:
            self._output = output

    def _local_change_allowed(self) -> bool:
        return not (self._nobody_sees_it or self._private or isinstance(self._scope, OneApp) or self._confirm_all)

    def _output_epoch(self) -> int:
        if not self._local_change_allowed():
            raise NoSound("output access withdrawn")
        return self._arbiter.epoch

    async def _sound_changed(self, command: Command) -> bool:
        asked = instant_mod.sound_change(command.text, _language_name(command))
        if asked is None or self._output is None or not self._local_change_allowed():
            return False
        change, heard, chinese = asked
        if change.may_mean_the_answer and self._follows_the_model(command):
            return False
        sound = self._output()
        level = await self._sound_level(sound)
        if level is None or not self._local_change_allowed() or change.wants(heard, level) is None:
            return False
        self._last_without_model, self._last_answered = command.task, None
        agent = SoundAgent(change, heard, sound, self._output_epoch, self._arbiter.admit, mode=self._mode, chinese=chinese)
        await self._run_local(command, agent)
        return True

    async def _sound_level(self, sound: Sound) -> Level | None:
        try:
            return await asyncio.wait_for(asyncio.to_thread(sound.level), SOUND_READ_TIMEOUT_S)
        except (NoSound, TimeoutError):
            return None

    async def _run_local(self, command: Command, agent: LocalAgent) -> None:
        self._asked_for = str(agent.title()) if isinstance(agent, TimerAgent) else command.text
        self._unheard.setdefault(command.task, deque(maxlen=UNHEARD_MOST))
        await self._begin(command.task, command.text, agent, pictures=_shows_pictures(command))

    def _instant_intent(self, command: Command) -> instant_mod.Intent | None:
        """The instant command that is asked for, unless its words can mean what was just done or answered."""
        intent = instant_mod.match(command.text)
        if intent is not None and intent.command.may_mean_the_answer and self._follows_an_answer(command):
            return None
        return intent

    def _follows_an_answer(self, command: Command) -> bool:
        return self._last_answered == command.task or self._follows_the_model(command)

    def _follows_the_model(self, command: Command) -> bool:
        """Whether the turn before this one was the model's, or cannot be told, as after a new start of the bridge."""
        return command.type == "follow_up" and self._last_without_model != command.task

    def _means_the_window(self, text: str) -> bool:
        """Whether "put it back" is about a window, because the request before it moved one."""
        moved = window_size.moves(self._asked_for) or window_pair.requested(self._asked_for) is not None
        return moved and window_size.requested(text) == "back"

    async def _undone(self, command: Command) -> bool:
        if self._driving is None or self._private or command.fields.get("early") is True:
            return False
        if self._mode != "act" or not self._undo.typed or not asks_undo(command.text):
            return False
        if self._means_the_window(command.text):
            return False
        self._asked_for = command.text
        self._clear_instant_cache()
        self._unheard.setdefault(command.task, deque(maxlen=UNHEARD_MOST))
        agent = UndoAgent(self._undo, self._driving, one_app=isinstance(self._scope, OneApp))
        await self._begin(command.task, command.text, agent, pictures=_shows_pictures(command))
        return True

    async def _ask(self, command: Command, text: str) -> None:
        """Runs a request; ``text``: its words, with what came before them when the agent has no memory of it."""
        self._clear_instant_cache()
        self._window_kind = window_size.BY_THE_MODEL
        self._asked_for = command.text  # as typed or said: once done, a sentence said while it ran may follow it
        self._given = _by_user(command, self._last_request)
        await self._begin(command.task, self._request(command, text), self._agent, pictures=_shows_pictures(command),
                          save=TextEditSave.requested(self._mode, command.text))

    def _request(self, command: Command, text: str) -> str:
        """What the agent gets for ``text``: the mode, the notes for its apps and the scope around it."""
        request = with_preamble(self._mode, _with_notes(command, text, self._scope), command.text,
                                language=_language_name(command), titles=_ui_language_name(command))
        if isinstance(self._scope, OneApp):
            request = private_preamble(request)
        return self._scope.instructions(request)

    def _say_model(self) -> None:
        """The panel's label: which model this run asks."""
        if self._task_model is not None:
            model, brain = self._task_model
            self._run.say("task_model", model=model, brain=brain)

    def _instant_worker_token(self) -> object:
        if self._driving is None:
            return None
        return getattr(self._driving.worker, "_newest", None)

    def _clear_instant_cache(self) -> None:
        self._instant_cache = None

    def _requested_window(self, command: Command) -> Target | None:
        read = self._instant_target
        if "x11_target" not in command.fields:
            return read() if read is not None else None
        if not isinstance(read, instant_mod.X11Reader):
            return None
        return read.for_request(command.x11_target)

    async def _read_window(self, command: Command) -> Target | None:
        without_esc = self._run is not None and self._run.keys.held
        limit = TARGET_READ_WITHOUT_ESC_S if without_esc else TARGET_READ_TIMEOUT_S
        return await asyncio.wait_for(asyncio.to_thread(self._requested_window, command), limit)

    async def _window_to_start_in(self, command: Command) -> Target | None:
        try:
            target = await self._read_window(command)
        except Exception as error:  # noqa: BLE001 - without a window the agent finds it
            log.warning("The window in front was not read for an instant command: %s", type(error).__name__)
            return None
        if target is None:
            log.warning("No window was found for an instant command")
        return target

    async def _instant_step(self, command: Command) -> tuple[InstantStep, float, float] | None:
        """Match a finalized request and bind its concrete target window; None falls back to the planner."""
        if (intent := self._instant_intent(command)) is None:
            return None
        t_lookup = time.perf_counter()
        target = instant_mod.target_of(intent.command, await self._window_to_start_in(command))
        lookup_ms = (time.perf_counter() - t_lookup) * 1000.0
        t_build = time.perf_counter()
        cached_binding: tuple[int, int] | None = None
        if (
            target is not None
            and self._instant_cache is not None
            and not isinstance(self._scope, OneApp)
            and self._mode == "act"
            and not self._confirm_all
            and not self._private
            and self._driving is not None
            and not getattr(self._driving.worker, "fresh", False)
            and not getattr(self._driving.worker, "unconfirmed", False)
            and self._instant_cache.matches(
                target,
                worker_token=self._instant_worker_token(),
                holds=self._arbiter.epoch,
                now=time.monotonic(),
            )
        ):
            cached_binding = (self._instant_cache.app_id, self._instant_cache.window_ref)
        step = instant_mod.build_step(
            intent,
            target=target,
            scope=self._scope,
            platform=PLATFORM,
            language=_language_name(command),
            cached_binding=cached_binding,
        )
        build_ms = (time.perf_counter() - t_build) * 1000.0
        if step is None:
            return None
        return (step, lookup_ms, build_ms)

    def _scrolling(self) -> bool:
        return isinstance(self._instant_agent, InstantAgent) and self._instant_agent.scrolling

    async def _ready_for(self, step: InstantStep, current: Target | None) -> str | None:
        """Why the step may not go to the window found just before it, or None once that window is in front of its small one."""
        changed = instant_mod.target_matches(step.target, current, self._scope)
        if current is None:
            return changed
        if changed is not None:
            return self._changed_window(step, current, changed)
        if current.small_window is None:
            return None
        return await self._covered_window(step, current)

    async def _covered_window(self, step: InstantStep, current: Target) -> str | None:
        if self._scrolling():
            return Message("done.notInFront")
        if step.aim is not None:
            return LeftToTheAgent("done.notInFront")
        show, held = self._show, self._arbiter.epoch
        meant = instant_mod.target_of(commands.ALL[step.action], current) is not None and isinstance(show, BringsWindows)
        in_front = meant and await while_wanted(lambda wanted: show.bring(current.window, wanted),
                                                lambda: self._arbiter.free and self._arbiter.epoch == held)
        return None if in_front else LeftToTheAgent("done.notInFront")

    def _changed_window(self, step: InstantStep, current: Target, changed: Message) -> Message:
        # The first Mac capture can add a sharing indicator to the driver's window list.
        if step.seen is None or changed.code != "done.windowsChanged":
            return changed
        if replace(step.target, mac_rows=current.mac_rows) != current:
            return changed
        intent = instant_mod.Intent(commands.ALL[step.action], step.cjk)
        look = instant_mod.build_step(intent, target=current, scope=self._scope, platform=PLATFORM)
        return Reobserve(look) if look is not None else changed

    async def _handoff_block(self) -> Message | None:
        if self._arbiter.stopped:
            return Message("done.interrupted")
        await self._arbiter.admit()
        if self._nobody_sees_it:
            return Message("done.interrupted")
        if self._brain_stopped:
            raise AgentFailed(BRAIN_PRIVATE)
        return Message("done.privateNow") if self._private else None

    async def _hand_over(self, command: Command, conversation_id: str, on_event: OnEvent, authorize: Authorizer,
                         note: str = "") -> str:
        if blocked := await self._handoff_block():
            return blocked
        if self._mode == "act" and not self._background:
            authorize.bring_forward_with(self._show)
        self._say_model()
        self._window_kind = window_size.BY_THE_MODEL
        if authorize.ask_first is not None:
            authorize.ask_first.begin()
        authorize.undo = self._undo_for(self._agent)  # from here it is the agent's request
        return await self._agent.run(self._request(command, self._with_recaps(command)) + note, conversation_id, on_event, authorize)

    async def _run_instant(
        self,
        command: Command,
        step: InstantStep,
        *,
        started_at: float | None = None,
        target_lookup_ms: float = 0.0,
        build_step_ms: float = 0.0,
    ) -> None:
        self._asked_for = command.text
        self._last_without_model, self._last_answered = command.task, None
        self._unheard.setdefault(command.task, deque(maxlen=UNHEARD_MOST))

        async def recheck() -> str | None:
            if self._private:
                return Message("done.privateNow")
            if self._instant_target is None:
                return Message("done.windowUnread")
            try:
                current = await self._read_window(command)
            except TimeoutError:
                return Message("done.lateCheck")
            except Exception:  # noqa: BLE001 - target lookup errors fail closed
                return Message("done.windowUnread")
            if self._private:
                return Message("done.privateNow")
            return await self._ready_for(agent.current_step, current)

        def save_binding(app_id: int, window_ref: int) -> None:
            if (
                isinstance(self._scope, OneApp)
                or self._private
                or any((self._confirm_all, step.target.mac_rows, step.aim))
                or self._mode != "act"
            ):
                self._instant_cache = None
                return
            # Tab switches intentionally change the active tab title inside the same OS window,
            # so allow the next command on the same (app, os_window, visible_count) to reuse the binding
            # while still rechecking exact title during the command itself.
            tab_switch = commands.ALL[step.action].retitles
            self._instant_cache = CachedWindowBinding(
                app=step.target.app.strip().casefold(),
                os_window=step.target.window,
                title=None if tab_switch else step.target.title,
                visible_count=step.target.visible_count,
                app_id=app_id,
                window_ref=window_ref,
                worker_token=self._instant_worker_token(),
                holds=self._arbiter.epoch,
                saved_at=time.monotonic(),
                match_title=not tab_switch,
            )

        run_log = (
            RunLog.start(self._run_log_folder, clock=time.perf_counter)
            if self._run_log_folder is not None
            else RunLog.off()
        )
        agent = agent_for(step)(
            step,
            self._driving.desktop,
            worker=self._driving.worker,
            mode=self._mode,
            scope_kind="one_app" if isinstance(self._scope, OneApp) else "every_app",
            recheck_target=recheck,
            focus=self._instant_focus,
            started_at=started_at,
            target_lookup_ms=target_lookup_ms,
            build_step_ms=build_step_ms,
            run_log=run_log,
            on_timing=self._on_instant_timing,
            on_binding=save_binding,
            on_invalidate_binding=self._clear_instant_cache,
            holds_epoch=lambda: self._arbiter.epoch,
            hand_over=partial(self._hand_over, command),
            steer=getattr(self._agent, "steer", None),
            hold_changed=getattr(self._agent, "hold_changed", None),
        )
        await self._begin(command.task, command.text, agent, pictures=_shows_pictures(command))

    def _steer(self, command: Command) -> bool:
        """A new instruction for the running task (a ``follow_up`` for it), typed or said: whether the agent took it.
        A question open now is withdrawn, answered no; the app hears ``steer`` taken or not_taken."""
        if self._desktop_timers and timers.reminder(now_said(command.text.strip())):
            self._run.say("steer", state="not_taken")
            return False
        if self._scrolling():
            taken = self._arbiter.signal(new_instruction(command.text))
            if taken and not self._instant_agent.scroll_current():
                self._confirmations.withdraw()
            self._run.say("steer", state="taken" if taken else "not_taken")
            return taken
        instruction = self._scope.instructions(_with_notes(command, command.text, self._scope))
        if self._arbiter.signal(new_instruction(instruction)):
            self._confirmations.withdraw()
            self._change_checks(command.text)
            self._authorize.given += _by_user(command)
            self._requests.append(command.text)
            self._run.say("steer", state="taken")
            return True
        self._run.say("steer", state="not_taken")
        return False

    def _change_checks(self, words: str) -> None:
        """Check the result against the request and every change to it."""
        authorize = self._authorize
        authorize.new_app_request(words)
        if authorize.ask_first is not None:
            authorize.ask_first.heard(without_passwords(words, [*self._requests, *authorize.given]))
        if authorize.outcome is None:  # on Linux, or not in Act mode: nothing is checked
            return
        authorize.outcome = authorize.outcome.after(words)
        authorize.save = (TextEditSave.requested(self._mode, words) if authorize.save is None else
                          authorize.save.after(words, saving_forbidden="save" in authorize.outcome.forbidden))

    async def _follow_up(self, command: Command) -> None:
        # The task is still running. An agent that takes instructions mid-run carries on with this one at
        # its next model call, in the same run (no "stopped", the step numbers go on). A question open now
        # was asked for the old instruction: it is withdrawn, answered no, never taken as a yes; a pause
        # stays, but for the one that typing the instruction made (``_go_on_after_typing``). An agent that cannot take one (classic, a driven task), or a run being stopped, goes on as
        # it was: the app says so, and nothing is started over. Words the app typed while the task ran
        # ("steer") are never a new run, also when the run has ended meanwhile.
        if self._running() and self._run.task == command.task:
            taken = self._steer(command)
            typed = command.fields.get("steer") is True and not self._voice_steer_sent(command, taken)
            if typed and taken:
                self._go_on_after_typing()
            return
        if command.fields.get("steer") is True:
            self._emit(Event("steer", {"task": command.task, "state": "not_taken"}))
            self._voice_steer_sent(command, False)
            return
        await self._next_turn(command)

    async def _next_turn(self, command: Command) -> None:
        """A request that follows a finished task."""
        if command.task not in self._conversations:  # a bridge started since, for example after a model change
            self._conversations[command.task] = uuid4().hex
            self._unheard[command.task] = deque(maxlen=UNHEARD_MOST)
        recap = _recap(self._with_words_before(command))
        came_with = command.task, recap
        again = came_with == self._came_with and not self._last_request  # Retry: the failed request, with the recap it had
        self._came_with = came_with
        if recap and not again and command.task in self._unheard:
            self._unheard[command.task].append(recap)
        if await self._done_here(self._said_again(command)):
            return
        await self._ask(command, self._with_recaps(command))

    def _with_recaps(self, command: Command) -> str:
        """The request, after a recap of the turns that the agent, which gets it now, has not seen."""
        recaps = self._unheard.pop(command.task, ())
        self._last_without_model = None
        return "\n".join(recaps) + CARRY_ON + command.text if recaps else command.text

    def _go_on_after_typing(self) -> None:
        """Sending a typed change hands the desk back, as Resume does, when typing it is what paused the task. A pause
        from the button or from voice stays."""
        if self._arbiter.held_by_hands_alone:
            self._resume_run()
        elif self._arbiter.free and self._hands_off is not None:
            self._hands_off.started()  # the Enter that sent it does not count

    def _voice_steer_sent(self, command: Command, taken: bool) -> bool:
        """The app sent a change on: if it is the one voice handed it, voice hears whether the agent took it. Whether it was."""
        sent = (command.task, command.text.strip())
        if sent not in self._spoken_changes:
            return False
        self._spoken_changes.remove(sent)
        for task, text, answer in self._voice_steers:
            if task == command.task and text == command.text.strip() and not answer.done():
                answer.set_result(taken)
                break
        return True

    async def _drive_task(self, command: Command) -> None:
        """Start a task whose steps come from another agent, one step command at a time."""
        self._clear_instant_cache()
        if self._driving is None:
            self._emit(Event("failed", {"task": command.task, "reason": DRIVING_OFF, "detail": NOTHING_CHANGED}))
            return
        self._take_mode(command)
        self._conversations[command.task] = uuid4().hex
        await self._begin(command.task, command.text, Driver(self._driving))

    async def _step(self, command: Command) -> None:
        driver = self._driver_of(command.task)
        if driver is None:
            if self._driving is not None:
                self._driving.answer(StepAnswer(command.id, "no_task", note=NO_TASK))
            return
        # As if the holds of commands sent after this step were still to come: the step was asked for before them.
        holds = self._arbiter.epoch - sum(ahead.holds for ahead in self._ahead)
        driver.step(command.id, command.title, command.code, holds=holds)

    async def _finish(self, command: Command) -> None:
        driver = self._driver_of(command.task)
        if driver is not None:
            driver.finish(command.summary)

    def _driver_of(self, task: str) -> Driver | None:
        """The driver of this task while it runs; None for a task the app's own agent runs, or none."""
        if not self._running() or self._run.task != task:
            return None
        return self._driver

    async def _stop(self, command: Command) -> None:
        # The active task may have changed since arrived() checked this command.
        # Internal stops without a target still cancel the current run.
        if "task" in command.fields and self._running() and self._run.task != command.task:
            return
        self._clear_instant_cache()
        self._repeatable = None
        reason = command.said("reason")
        await self._end_run(Run.stopped if reason is None else lambda run: run.incomplete(reason))
        # With no task going too: what an earlier task's code left running in the driver's worker ends.
        clear = getattr(self._agent, "clear", None)
        if callable(clear):
            cleared = clear()
            if inspect.isawaitable(cleared):
                await cleared

    async def _pause(self, command: Command) -> None:
        if not self._running() or self._run.task != command.task:
            return
        self._clear_instant_cache()
        self._pause_by_button()

    def _pause_by_button(self) -> None:
        if self._arbiter.signal(pause_button(PAUSED_BY_USER), running=self._running()) and self._authorize is not None:
            self._authorize.paused(by_your_input=False)

    async def _resume(self, command: Command) -> None:
        if self._running() and self._run.task == command.task:
            self._resume_run()

    def _resume_run(self) -> None:
        if not self._arbiter.signal(resume_button(), running=self._running()):
            return
        if self.live is not None:
            self.live.resumed_by_button()
        if self._authorize is not None:
            self._authorize.resumed()
        self._pause_ahead()

    def _pause_ahead(self) -> bool:
        for ahead in self._ahead:
            if ahead.command.type == "pause" and ahead.command.task == self._run.task:
                before = self._arbiter.epoch
                self._pause_by_button()
                ahead.holds += self._arbiter.epoch - before
                return True
        return False

    async def _answer(self, command: Command) -> None:
        if self._hands_off is not None:
            self._hands_off.started()
        self._confirmations.answer(command.id, command.allow)

    async def _voice_pcm(self, command: Command) -> None:
        if self.live is None or not self.live.on or self._private or isinstance(self._scope, OneApp):
            return
        if len(command.pcm) != 856:  # exactly 320 mono PCM16 samples
            return
        try:
            frame = base64.b64decode(command.pcm, validate=True)
        except (ValueError, binascii.Error):
            return
        if len(frame) == 640:
            self.live.feed(frame)

    async def _voice_queue_cancel(self, command: Command) -> None:
        if self.live is not None:
            self.live.cancel_queue()

    async def _voice_queue_wait(self, command: Command) -> None:
        if self.live is not None:
            self.live.wait_for_guide(command.on)

    async def _voice_number_answer(self, command: Command) -> None:
        if self._hands_off is not None:
            self._hands_off.started()
        if self.live is not None:
            self.live.answer_number(command.id, command.yes)

    async def _voice_sound(self, command: Command) -> None:
        if self.live is not None:
            self.live.set_sound(command.on)

    async def _device_reopens(self, command: Command) -> None:
        if self.live is not None and self.live.on:
            self.live.lost_microphone()

    async def _device_failed(self, command: Command) -> None:
        if self.live is not None and self.live.on:
            await self.live.turn_off(device_failure(command.said("reason"), command.fields.get("denied")))

    def _bind_dispatch_check(self, authorize: Authorizer) -> None:
        current = self._instant_agent.scroll_current if isinstance(self._instant_agent, InstantAgent) else lambda: True
        authorize.dispatch_allowed = lambda: not self._nobody_sees_it and current()

    def _stop_scrolling_for_privacy(self, on: bool) -> None:
        if on and isinstance(self._instant_agent, InstantAgent):
            self._instant_agent.stop_scrolling()

    async def _private_mode(self, command: Command) -> None:
        """The app's core says Private mode was chosen or left while this bridge runs: cloud voice goes off at once,
        and so does a realtime brain. Its run ends now with why, and this bridge asks it nothing more (the core starts
        another bridge, without the brain, for the next task)."""
        self._clear_instant_cache()
        self._forget_typing()
        self._privacy_changes += int(command.on)
        self._stop_scrolling_for_privacy(command.on)
        self._private = command.on or any(ahead.command.type == "private_mode" for ahead in self._ahead)
        if command.on and self.live is not None and self.live.on:
            await self.live.turn_off(PRIVATE_REFUSAL)
        if command.on and self._task_model is not None and self._task_model[1]:
            self._brain_stopped = True
            if self._brain_must_stop():
                self._run.failed(RuntimeError(BRAIN_PRIVATE))
                await self._halt()
        await self._forget_what_was_read(command.on)

    async def _forget_what_was_read(self, private: bool) -> None:
        """The driver of the app's agent is kept between tasks, with the windows they read: it begins anew."""
        self._asked_in = "", []
        chosen = getattr(self._agent, "private_mode", None)
        if callable(chosen):
            await chosen(private)

    def _brain_must_stop(self) -> bool:
        """Whether a task runs with a realtime brain, which Private mode ends."""
        return self._task_model is not None and self._task_model[1] and self._running() and self._driver is None

    def _voice_refusal(self, command: Command) -> str:
        if not self._every_app_shown():
            return PRIVATE_REFUSAL
        if self._running():
            return RUNNING_REFUSAL
        provider = command.fields.get("voice_provider", "gemini")
        if provider == "gpt-live":
            if command.fields.get("voice_continuous") is not True:
                return Message("voiceOff.gptLiveAsks")
            if self.live is None or provider not in self.live.providers:
                return Message("voiceOff.gptLiveKey")
            if not live_openai.installed():
                return Message("voiceOff.gptLiveExtra")
        elif "voice_continuous" in command.fields:
            return Message("voiceOff.gptLiveOnly")
        if self.live is None:
            return NO_LIVE_VOICE
        return self.live.select_provider(provider) or self.live.missing_local()

    async def _set_live_voice(self, command: Command) -> None:
        """Cloud voice on or off. Only the overlay sends this, for its switch or as the person opens the bar: no remote action, MCP tool or
        voice intent can make the line, and Private mode refuses it."""
        if not command.on:
            self._voice_screen = self._voice_screen_idle = self._voice_answers = False
            if self.live is not None:
                self.live.answers = False
                await self.live.turn_off(why=str(command.fields.get("why") or "overlay"))
            else:
                self._emit(Event("live_voice", {"on": False, "connected": False, "spent_usd": 0.0, "reason": ""}))
            return
        if self.live is not None and self.live.on:
            return  # duplicate requests cannot switch providers or hide an active microphone
        refusal = self._voice_refusal(command)
        if refusal:
            self._emit(Event("live_voice", {"on": False, "connected": False, "spent_usd": 0.0, "reason": refusal}))
            return
        pictures = self.live.provider in (*EARS, "gpt-live")
        self._voice_screen = pictures and command.fields.get("voice_screen") is True
        self._voice_screen_idle = pictures and command.fields.get("voice_screen_idle") is True
        # Only the voices under the same rule (EARS) are told of the question and given the answer tool.
        self._voice_answers = self.live.provider in ANSWERING_EARS and command.fields.get("voice_answers") is True
        self.live.answers = self._voice_answers
        self.live.set_sound(command.fields.get("voice_sound") is not False)
        self.live.shows_reply = "voice_reply" in command.fields.get("ui", ())
        self.live.shows_number = "voice_number" in command.fields.get("ui", ())
        # "My language" in Settings: each ear's speech recognition is told it, where its API takes a hint.
        self.live.language = picked_language(command.fields.get("language"))
        self.live.turn_on(unheard=command.fields.get("voice_unheard") is True)
        self._prepare_own_driver()

    def _voice_hands(self) -> VoiceHands:
        """What cloud voice may do: the pause button's pause and resume, a stop, a follow-up to the running task."""

        def pause() -> bool:
            self._stop_closing()
            return self._pause_by_voice()

        def resume() -> bool:
            if self._arbiter.holder == "user_input":
                # Your hands' pause, gone on by your spoken words (the user's decision, 2026-12-21): as strong as
                # Resume, with the touch that paused it forgiven and no grace after it (``resumed_by_voice``).
                changed = self._arbiter.signal(voice_resume_after_hands(), running=self._running())
                if changed and self._hands_off is not None:
                    self._hands_off.resumed_by_voice()
            else:
                changed = self._arbiter.signal(voice_resume(), running=self._running())
            if changed and self._authorize is not None:
                self._authorize.resumed()
            return changed

        async def steer(text: str) -> bool:
            # The same path as an instruction typed while the task runs: the app sends it on as a follow_up with
            # "steer", so its own state has it (one at a time, a question held back meanwhile, kept with the task).
            # Taken only once that follow_up came and the agent took it; meanwhile the speaking hold stays, so the
            # agent does not go on with the old plan. The app may not send it (another change is on its way, your
            # hands have the desk): after VOICE_STEER_WAIT_S it was not taken, and voice says so.
            if not self._running():
                return False
            waiting = (self._run.task, text.strip(), asyncio.get_running_loop().create_future())
            self._voice_steers.append(waiting)
            self._spoken_changes.append(waiting[:2])
            self._emit(Event("voice_steer", {"task": waiting[0], "text": text}))
            try:
                return await asyncio.wait_for(asyncio.shield(waiting[2]), VOICE_STEER_WAIT_S)
            except TimeoutError:
                return False
            finally:
                self._voice_steers.remove(waiting)

        def release_soft_hold() -> bool:
            if self._closing is not None:
                self._closing.let_go = True  # the task goes on once the window is gone (``_close_window``)
                return False
            return self._release_soft_hold()

        def soft_hold() -> bool:
            self._stop_closing()  # the user speaks again: a window not closed yet is not closed
            # While voice may answer the question on screen, the run already waits at it and does nothing. Speaking then
            # takes no hold: a hold while a question is open voids its answer (Authorizer), so a spoken yes would never
            # run. A spoken pause, stop or change still does what it does; with the switch off, nothing changes.
            if self._open_question() is not None:
                return False
            if self._closing is not None:
                self._closing.let_go = False  # the hold is the new sentence's
            # A sentence that starts while the last one still holds keeps that hold: it is this sentence's to let go.
            return self._arbiter.signal(voice_soft_hold(), running=self._running()) or self._arbiter.holder == VOICE_SOFT

        def status() -> str:
            if not self._running():
                return "no task is running"
            return "a task is paused" if self._arbiter.paused else "a task is running"

        async def answer(request_id: str, allow: bool) -> bool:
            # The same path as the card's buttons: the overlay gets the answer and sends it as its button would, with
            # the button's checks (the question's picture on screen, no new instruction on its way), or not at all.
            # Answered so only once that answer came for this question; after VOICE_ANSWER_WAIT_S it was not.
            if self._open_question() is None or self._asked is None or self._asked[1] != request_id:
                return False
            waiting = self._confirmations.pending(request_id)
            if waiting is None:
                return False
            self._emit(Event("voice_answer", {"task": self._run.task, "id": request_id, "allow": allow}))
            try:
                return await asyncio.wait_for(asyncio.shield(waiting), VOICE_ANSWER_WAIT_S) is allow
            except TimeoutError:
                return False

        def status_step() -> int | None:
            # Local only. A step is announced before its action finishes.
            if PLATFORM != "darwin" or not self._running():
                return None
            step = self._run.last_step
            return step[0] if step else 0

        def progress() -> str:
            # Step titles are written from the screen: they go only with the task's picture switch (voice_screen).
            if not self._voice_screen or self.live.provider not in EARS:
                return ""
            step = self._run.last_step if self._running() else None
            if step is None:
                return "no step yet" if self._running() else ""
            n, title = step
            return f"{n} step{'s' if n != 1 else ''} so far; the last one: {title}"

        return VoiceHands(
            running=self._running, status=status, pause=pause, resume=resume, stop=self._halt, steer=steer,
            last_request=lambda: self._last_request,
            requests=lambda: self._requests,
            soft_hold=soft_hold,
            release_soft_hold=release_soft_hold,
            # The screen goes only when the user turned it on with voice, for a task that runs and is not paused,
            # never while one app is shared (Private mode). Not while the task is paused either (the hold while the
            # user speaks is no pause: they may ask about it).
            may_show=self._may_show_task,
            paused=lambda: self._running() and self._arbiter.holder == VOICE,
            paused_by_other=lambda: (self._running() and self._arbiter.paused
                                     and self._arbiter.holder not in (*VOICE_HOLDS, "user_input")),
            paused_by_hands=lambda: self._running() and self._arbiter.paused and self._arbiter.holder == "user_input",
            # With no task: only with its own switch, and never in Private mode or while one app is shared.
            may_show_idle=self._may_show_idle,
            find_window=self._find_window,
            close_window=self._close_window,
            names_here=self._names_here,
            screen_enabled=self._screen_enabled,
            picture=self._voice_picture,
            progress=progress, status_step=status_step,
            question=self._open_question,
            question_words=self._question_words,
            answer=answer,
            asking=lambda: self._running() and self._confirmations.waiting,
            soft_held=lambda: self._running() and self._arbiter.holder == VOICE_SOFT,
            warm=self._warm_driver,
            kind_of=self._kind_of,
        )

    def _kind_of(self, sentence: str, paused: bool, waiting: list[str]) -> Awaitable[str | None] | None:
        """What kind of thing a spoken sentence is, by the user's own model (lost_words.py). None: none may be asked. A task
        that another agent drives (MCP) is not told to it."""
        judge = getattr(self._agent, "judge", None)
        if judge is None or self._brain_stopped or not self._every_app_shown() or self._running() and self._driver is not None:
            return None
        asked, offered = _lost_question(sentence, self._requests if self._running() else [], paused, waiting)

        async def ask() -> str | None:
            return lost_words.kind(await judge(asked), offered)

        return ask()

    def _release_soft_hold(self) -> bool:
        if self._arbiter.holder != VOICE_SOFT:
            return False
        # Hands on the desk in Act mode: they hold it now. Not while a question is open (your hands answer it), and
        # not in Guide or Dry run, where your hands do the work.
        hands_on = self._hands_pause() and self._task_hands_off.user_active()
        if hands_on and self._pause_for_hands("hold_release"):
            return False
        return self._arbiter.let_go_of_speaking()

    def _pause_by_voice(self) -> bool:
        changed = self._arbiter.signal(voice_pause(), running=self._running())  # takes over the speaking hold
        if changed and self._authorize is not None:
            self._authorize.paused(by_your_input=False)
        return changed

    def _stop_closing(self) -> None:
        """A window that is about to be closed is not. One already asked to close cannot be called back."""
        self._called_off += 1  # one still looked for, too (``_find_window``)
        if self._closing is not None:
            self._closing.stopped = True

    def _closes_here(self) -> bool:
        """Whether this session may ask the driver itself: every app is shared, and no task without a model uses that
        same driver (an instant command, an undo, a driven task)."""
        busy = self._running() and (self._driver is not None or self._instant_agent is not None)
        return (sys.platform in ("win32", "darwin") and self._every_app_shown() and not busy
                and not self._nobody_sees_it and getattr(self._driving, "desktop", None) is not None)

    def _gate_lets_close(self, found: close_app.Found) -> bool:
        """The gate as the settings are now, for exactly the call that would go out. Safe mode asks before every close,
        Normal mode before none. Where it would ask, or this mode acts
        on nothing, the task's model is given the words instead, and its question comes as ever."""
        gate = Gate(self._mode, self._scope, self._confirm, self._confirm_all)
        code = close_app.close_code(found)
        return self._mode == "act" and gate.check(close_app.CLOSE_TITLE, code, risky=True) is Decision.ALLOW

    async def _find_window(self, words: str, meant: str) -> close_app.Found:
        """The one window that the user's sentence orders closed. ``SEVERAL`` also when the gate would
        ask; ``UNKNOWN`` when it cannot be looked for from here or no answer came."""
        names = close_app.asked(words)
        if not names or not self._closes_here():
            return close_app.Found(close_app.UNKNOWN)
        before = self._called_off
        result = await self._ask_driver(close_app.FIND_TITLE, close_app.find_code(names, meant),
                                        close_app.FIND_TIMEOUT_S, self._closes_here)
        if before != self._called_off:
            return close_app.Found(close_app.CALLED_OFF)
        if result is None:
            return close_app.Found(close_app.UNKNOWN)
        found = close_app.found_in(result)
        if found.what == close_app.ONE and (not self._gate_lets_close(found)
                                            or close_app.quits(words) and (sys.platform == "darwin" or found.left)
                                            or found.left and close_app.every(words)):
            return replace(found, what=close_app.SEVERAL)
        return found

    async def _names_here(self, words: str, meant: named_here.Target) -> bool:
        """Whether the user's words name an app or a window of this computer (named_here.py). False when it cannot be looked
        for from here, one app being shared included, or no answer came."""
        if not self._closes_here():
            return False
        if meant.place:
            return True
        if sys.platform != "darwin" and not driver_patches.offers_closed_apps():
            meant = meant._replace(opens="")  # an app that does not run can be looked up only where the driver can tell
        before = self._called_off
        result = await self._ask_driver(named_here.TITLE, named_here.code(meant.opens), close_app.FIND_TIMEOUT_S, self._closes_here)
        return result is not None and before == self._called_off and named_here.named(words, meant, result)

    def _close_window(self, found: close_app.Found, still: Callable[[], bool]) -> Awaitable[str]:
        """Holds the task from this call on, not from when the loop comes to it: the sentence may end in between, and that
        lets a held task go. One that nothing holds is held here: speaking takes no hold while a question is on screen,
        and that may be answered by now. Seen through once begun, also when voice is switched off."""
        closing = self._closing = _Closing()
        # Not while a question is open: a hold voids its answer, and nothing is closed then (``may`` below).
        if self._running() and not self._arbiter.paused and not self._confirmations.waiting:
            closing.let_go = self._arbiter.signal(voice_soft_hold(), running=True)  # no sentence is there to end it
        closing.task = asyncio.ensure_future(self._close_now(closing, found, still))
        return asyncio.shield(closing.task)

    async def _close_now(self, closing: _Closing, found: close_app.Found, still: Callable[[], bool]) -> str:
        """Closes it beside the task, which is held meanwhile and is not ended: what came of it (close_app).

        The step under way is let end first, for a moment, then cut as a pause cuts it: two hands never act at once. What
        the task had planned is void, and its model is told to look again. A task this paused goes on only once the
        window is gone and nobody stopped, paused or spoke since."""
        run = self._run if self._running() else None

        def may() -> bool:
            return (not (closing.stopped or closing.over) and still() and self._closes_here()
                    and self._gate_lets_close(found) and (self._run if self._running() else None) is run
                    and not self._confirmations.waiting and (run is None or self._arbiter.paused))

        def sent() -> bool:
            if not may():
                return False
            closing.sent = True
            if run is not None:
                self._confirmations.withdraw()
                steer = getattr(self._agent, "steer", None)
                if steer is not None:
                    steer(close_app.TOLD_AGENT)
            return True

        cut = False
        try:
            if run is not None:
                until = time.monotonic() + STEP_OVER_S
                while self._authorize.under_way and may() and time.monotonic() < until:
                    await asyncio.sleep(0.02)
                if self._authorize.under_way and may():
                    cut = self._pause_by_voice()
                    await asyncio.sleep(0)  # the cut call lets go before the window is asked to close
            result = await self._ask_driver(close_app.CLOSE_TITLE, close_app.close_code(found),
                                            close_app.CLOSE_TIMEOUT_S, sent)
            came = close_app.NOT_SENT if not closing.sent else (
                close_app.UNSURE if result is None else close_app.came_of(result))
        finally:
            closing.over = True
            if self._closing is closing:
                self._closing = None
        if run is None or self._run is not run or not self._running():
            return came
        if came != close_app.CLOSED:
            # It may ask whether to save, or nobody knows: the task must not answer for the user, so it stays paused. Not
            # closed because the user spoke again: that sentence has the hold.
            if closing.sent or closing.let_go or not closing.stopped:
                self._pause_by_voice()
        elif closing.let_go and self._arbiter.holder == VOICE_SOFT:
            self._release_soft_hold()
        elif cut and not closing.stopped and still() and self._arbiter.holder == VOICE:
            if not (self._hands_pause() and self._task_hands_off.user_active()):  # else it stays paused: your hands act
                if self._arbiter.signal(voice_resume(), running=True):
                    self._authorize.resumed()
        return came

    async def _ask_driver(self, title: str, code: str, timeout: float, may: Callable[[], bool], *,
                          at_send: bool = False) -> dict | None:
        """One call to the driver on the session's own account, or None: it may not go now, it failed or it is not back
        in time. Asked at the last moment, after the call before it. Never cancelled: see ``_voice_picture``.
        ``at_send``: the driver's connection asks ``may`` again right before it sends."""
        again = {"may": may} if at_send else {}

        async def call() -> dict | None:
            async with self._own_calls:
                return await self._driving.desktop.call(title, code, **again) if may() else None

        calling = self._own_call = asyncio.ensure_future(call())
        done, _ = await asyncio.wait({calling}, timeout=timeout)
        if not done:
            calling.add_done_callback(lambda task: task.cancelled() or task.exception())
            log.info("%s: the driver was not back in time", title)
            return None
        if calling.exception() is not None:
            log.info("%s failed: %s", title, type(calling.exception()).__name__)
            return None
        return calling.result()

    async def _get_ready(self, command: Command) -> None:
        self._prepare_driver(getattr(self._agent, "get_ready", None))

    def _warm_driver(self) -> bool:
        self._prepare_own_driver()  # where it could not be when voice was turned on
        return self._prepare_driver(getattr(self._agent, "warm_driver", None))

    def _prepare_driver(self, prepare: Callable[[Callable[[], bool]], bool] | None) -> bool:
        """The user opens the bar or starts to speak: get the driver ready, with no task going and every app shared. A
        failure is left to the task, which connects at its own first call; it never ends the voice."""
        if self._running() or not self._may_prepare() or not callable(prepare):
            return False
        try:
            return prepare(self._may_prepare) is True  # asked again just before it is done
        except Exception as error:  # noqa: BLE001
            log.info("Getting the driver ready failed: %s", type(error).__name__)
            return False

    def _prepare_own_driver(self) -> None:
        """While voice is on, get this session's own driver ready too (Windows), once: the first window closed aloud waited
        2.9 s for it, just under ``close_app.FIND_TIMEOUT_S`` (2026-12-27). It stays, as after a first use, and takes
        about 165 MB: so never without voice. A failure, or one given up after ``CONNECT_S``, is left to that
        first call, and the next sentence tries again: the driver resets its worker before the call after one given up."""
        prepare = getattr(getattr(self._driving, "desktop", None), "prepare", None)
        tried = self._own_ready
        if not callable(prepare) or tried is not None and (not tried.done() or tried.result()):
            return

        def may() -> bool:
            return (sys.platform == "win32" and self.live is not None and self.live.on and not self._running()
                    and self._may_prepare() and self._closes_here())

        async def ready() -> bool:
            async with self._own_calls:
                if not may():
                    return False
                try:
                    return (await asyncio.wait_for(prepare(), CONNECT_S)).get("isError") is not True
                except Exception as error:  # noqa: BLE001
                    log.info("Getting the session's own driver ready failed: %s", type(error).__name__)
                    return False

        if may():
            self._own_ready = asyncio.create_task(ready())

    def _may_prepare(self) -> bool:
        return not self._arbiter.paused and self._every_app_shown()

    def _open_question(self) -> tuple[str, str] | None:
        """The question on screen now, as (id, words), for voice to answer: only with the user's switch for it, for the
        running task, while it is open, and never while one app is shared (Private mode). Its words are written from
        the screen, so they go to the model only with the task's picture switch (as its progress does)."""
        asked = self._asked
        if (not self._voice_answers or asked is None or not self._running() or self._run.task != asked[0]
                or self._confirmations.pending(asked[1]) is None or not self._every_app_shown()):
            return None
        return asked[1], asked[2] if self._voice_screen else ""

    def _question_words(self) -> str:
        """The words of the question on screen, for this machine alone: to tell that the user only says them back."""
        return self._asked[2] if self._open_question() is not None else ""

    def _every_app_shown(self) -> bool:
        return not self._private and not isinstance(self._scope, OneApp)

    def _screen_enabled(self) -> bool:
        """A preview may negotiate video only for a current, explicitly shared voice session."""
        return (self.live is not None and self.live.on and self._every_app_shown()
                and (self._voice_screen or self._voice_screen_idle))

    def _may_show_task(self) -> bool:
        return (self._voice_screen and self._running() and self._arbiter.holder in (None, VOICE_SOFT)
                and self._screen_enabled())

    def _may_show_idle(self) -> bool:
        return self._voice_screen_idle and not self._running() and self._screen_enabled()

    async def _voice_picture(self) -> bytes | None:
        """The picture for a sentence (``voice_screen``): while a task runs, the newest one its model was given (of the
        window it may see; no new capture); while none runs, one read of the screen through the driver. None when
        neither may go now or there is none."""
        if self._may_show_task():
            pictures = getattr(self._agent, "pictures", None)
            return pictures.take() if pictures is not None else None
        if not self._may_show_idle():
            return None
        desktop = getattr(self._driving, "desktop", None)
        if desktop is None:
            return None
        # A read not back in time is left to finish, never cancelled: a call cancelled here would leave the driver's
        # worker running it (real_desktop.reset), in the way of a task that starts next.
        async def read() -> dict:
            async with self._own_calls:
                return await desktop.call(voice_screen.IDLE_TITLE, voice_screen.IDLE_CODE)

        reading = asyncio.ensure_future(read())
        done, _ = await asyncio.wait({reading}, timeout=voice_screen.IDLE_TIMEOUT_S)
        if not done:
            reading.add_done_callback(lambda task: task.cancelled() or task.exception())
            log.info("No picture for cloud voice: the screen read was not back in time")
            return None
        if reading.exception() is not None:
            log.info("No picture for cloud voice: %s", type(reading.exception()).__name__)
            return None
        result = reading.result()
        # A task may have started, or Private mode been chosen, while the screen was read: then it does not go.
        return voice_screen.picture_of_result(result) if self._may_show_idle() else None

    async def _set_mode(self, command: Command) -> None:
        self._clear_instant_cache()
        self._take_mode(command)

    async def _model_access(self, command: Command) -> None:
        """Taken as it was read (``arrived``)."""

    def _sign_in_waits(self, waits: bool) -> None:
        if self._running():
            self._run.waits(WAITS_FOR_SIGN_IN) if waits else self._run.say("thinking")

    async def _keys_ready(self, command: Command) -> None:
        if self._running() and self._run.task == command.task:
            self._run.keys.ready()

    async def _pointer_ready(self, command: Command) -> None:
        if self._running() and self._run.task == command.task:
            self._run.bar.ready()

    async def _hands_ready(self, command: Command) -> None:
        if self._running() and self._run.task == command.task:
            self._run.hands.ready(command.agreement, command.ok)

    def _note_own_input(self, run: Run, kind: str, data: dict) -> None:
        """The agent's own clicks and keys are not yours: they must not pause it."""
        if self._hands_off is None:
            return
        if kind == "tool_call" and run.sends_input(data):
            self._hands_off.acting()
            if self._pointer_watch is not None and run.may_drag(data):
                self._pointer_watch.may_drag()
        elif kind in CALL_ENDED:
            self._hands_off.acted()

    async def _watch(self, run: Run) -> None:
        """Pause the moment you use the mouse or keyboard, not only just before a step."""
        while not run.ended:
            await asyncio.sleep(self._watch_every)
            self._hands_off.observe()  # busy or not: input that follows on from a start is traced through
            if self._hands_count(run) and self._hands_off.user_active():
                source = self._hands_off.activity_source() if isinstance(self._hands_off, HandsOff) else "activity"
                self._pause_for_hands(source)

    async def _watch_pointer(self, run: Run) -> None:
        """Pause when you keep moving the mouse, or (where your devices can be told from the agent's) press a key or
        button, also in the middle of one of the agent's own steps, where the time of the last input cannot tell you
        from the agent."""
        while not run.ended:
            await asyncio.sleep(POINTER_EVERY)
            if not self._hands_count(run):
                self._pointer_watch.look_away()
            elif self._pointer_watch.waving():
                self._pause_for_hands("pointer_motion")
            elif self._pointer_watch.pressed():
                self._pause_for_hands("key_or_button")

    def _hands_count(self, run: Run) -> bool:
        # Input while voice holds the task (the user speaking, or a spoken pause) turns that hold into your hands'
        # pause. Only a sentence begun after it (a spoken "继续" quoting the whole sentence) lets it go.
        free = (self._arbiter.free or self._arbiter.holder in VOICE_HOLDS) and not self._confirmations.waiting and not run.ended
        return free and self._hands_pause()

    def _pause_for_hands(self, source: str) -> bool:
        during_voice = self._arbiter.holder in VOICE_HOLDS
        if not self._arbiter.signal(user_input(YOU_MOVED_WHILE_VOICE if during_voice else YOU_MOVED)):
            return False
        if self._authorize is not None:
            self._authorize.paused(by_your_input=True)
        if self.live is not None and self.live.on:
            self.live.input_paused(source, during_voice)
        return True

    def _hands_pause(self) -> bool:
        """Whether your mouse and keyboard pause the task now: always in Act; in Background only while a step that
        took them over runs (your decision, 2026-12-21); never in Guide or Dry run, where your hands do the work."""
        if self._mode != "act" or self._task_hands_off is None:
            return False
        return not self._background or (self._authorize is not None and self._authorize.taking_over_now)

    def _running(self) -> bool:
        return self._run is not None and not self._run.ended

    async def _begin(self, task: str, request: str, agent: AgentPort, *, pictures: bool = False,
                     save: TextEditSave | None = None) -> None:
        """``pictures``: the overlay that sent the task shows a question's picture (it said so in ``ui``)."""
        privacy = self._privacy_changes
        await self._make_way()
        asked_for, self._asked_for, self._last_request = ("" if isinstance(agent, Driver) else self._asked_for), "", ""
        spoken, request = _voice_and_task_text(agent, request, asked_for)
        given, self._given = ([] if isinstance(agent, Driver) else self._given), []
        first_task, self._first_task = self._first_task == task, None
        if self.live is not None:
            self.live.forget()  # a reply to words said before this task never acts on it, also if the last one never ran
        if self._nobody_sees_it:
            return  # nobody would see the run: it does not begin
        if self._brain_stopped and not isinstance(agent, Driver):
            self._emit(Event("failed", {"task": task, "reason": BRAIN_PRIVATE, "detail": NOTHING_CHANGED}))
            return
        self._driver = agent if isinstance(agent, Driver) else None
        self._instant_agent = agent if isinstance(agent, (InstantAgent, UndoAgent, LocalAgent)) else None
        run = Run(task, self._emit, self._keys_timeout, screen=self._screen, hands_timeout=self._hands_timeout,
                  desktop=self._desktop_bounds)
        self._task_hands_off = self._hands_off
        self._spoken_changes.clear()
        self._arbiter.begin(run.say, on_resume=self._resumed, steer=getattr(agent, "steer", None),
                            on_change=getattr(agent, "hold_changed", lambda event, by: None))
        authorize = Authorizer(
            run,
            Gate(self._mode, self._scope, self._confirm, self._confirm_all),
            self._confirmations,
            self._arbiter,
            on_refused=_shown_when_refused(self._mode, run),
            on_allowed=run.pointed if self._mode == "guide" else lambda title, code: None,
            hands_off=self._task_hands_off,
            # Background mode: your mouse and keyboard pause only a step that takes them over (asked first).
            hands_only_taking_over=self._background,
            app_input_takes_over=APP_INPUT_TAKES_OVER,
            foreground=self._foreground,
            bar_in_front=self._bar_in_front,
            pictures=pictures,
            # Guiding or a dry run acts on no app; Background mode acts on it where it is;
            # Instant acts only on the already-bound window and never raises the old browser back over a switch.
            show=self._show if self._mode == "act" and not self._background and not isinstance(agent, InstantAgent) else None,
            acts_on_apps=self._mode == "act",
            bar=self._bar,
            runs_commands=self._runs_commands,
        )
        if self._task_hands_off is not None:
            self._task_hands_off.started()
        self._run = run
        run.asked_for = asked_for
        self._requests = [asked_for]
        self._asked_for = asked_for  # the user's own words: what is said about this task is in their language
        self._authorize = authorize
        self._bind_dispatch_check(authorize)
        authorize.undo = self._undo_for(agent)
        if self._mode == "act":
            authorize.ask_first = self._ask_first(self._conversations[task], asked_for, authorize)
        authorize.given = given
        authorize.asked_for = asked_for  # the words alone: the request below may gain a preamble and hints
        authorize.first_task = first_task
        said_before = self.live.held_at_start(spoken) if self.live is not None else None  # as said, no preamble
        if said_before == "stop":  # the user cancelled it before it began: it ends as it begins
            await self._end_at_start()
            return
        if self._mode == "act" and asked_for:
            authorize.new_app_request(asked_for)
            authorize.outcome = self._outcome(asked_for)
            if authorize.outcome:
                outcome = authorize.outcome
                request = outcome.calculation_hint() + request
                if outcome.shared_app and (outcome.sum_display or len(outcome.edits) > 1):
                    request = ("For run_plan use the shared app name as the app argument: "
                               f'{json.dumps(outcome.shared_app)}, never an instance ID from the tree.\n' + request)
                if outcome.shared_app and len(outcome.edits) > 1:
                    request = ("For requested edits, read the tree and use each text field's own ID, not "
                               "the caption beside it. If available, use one run_plan with a type step "
                               "per field. Check each value before any requested save.\n" + request)
        authorize.save = save
        if save is not None:
            request = save.guidance + "\n\n" + request
        run.say("thinking")
        if self._driver is None and self._instant_agent is None:
            self._say_model()
        if self._app_is_gone:
            return  # saying so found the app gone: no worker, no model call
        self._hold_at_start(said_before)  # after "thinking", so the panel shows the pause (review), before the first step
        self._desktop_start = self._arbiter.epoch + privacy
        self._bind_permission(agent)
        self._start_worker(agent, run, request, authorize)

    def _start_worker(self, agent: AgentPort, run: Run, request: str, authorize: Authorizer) -> None:
        if any(ahead.command.type == "stop" and ahead.command.task == run.task for ahead in self._ahead):
            self._arbiter.signal(stop())
        paused = self._pause_ahead()
        self._worker = asyncio.create_task(self._drive(agent, run, request, self._conversations[run.task], authorize, paused))

    async def _admit_start(self, authorize: Authorizer, paused: bool) -> None:
        if paused or self._arbiter.stopped or self._pause_ahead():
            await self._arbiter.admit()
        if authorize.ask_first is not None and self._instant_agent is None:
            authorize.ask_first.begin()

    def _ask_first(self, conversation: str, asked_for: str, authorize: Authorizer) -> AskFirst:
        """What judges this task's steps, told what the user asked for before it in the same conversation."""
        if self._asked_in[0] != conversation:
            self._asked_in = conversation, []
        earlier = self._asked_in[1]
        # A task another agent drives (MCP) has no model of the user's, but for this. In Private mode it has none at all.
        unshared = self._driver is not None and not self._every_app_shown()
        judge = None if self._brain_stopped or unshared else getattr(self._agent, "judge", None)
        asked_for = without_passwords(asked_for)
        judges = AskFirst(judge, asked_for, earlier, lambda text: authorize.hides(authorize.scrub(text)))
        judges.private = not self._every_app_shown()
        if asked_for:
            earlier.append(asked_for)
            del earlier[:-EARLIER]
        return judges

    def _undo_for(self, agent: AgentPort) -> UndoLog | None:
        """Where this run keeps what it types over: anew for each request that may act. A command without a model types
        nothing, so what the request before it typed can still be put back. Nothing is kept of a driven task."""
        if self._mode != "act":
            return None
        if isinstance(agent, UndoAgent):
            return None
        if not isinstance(agent, (InstantAgent, LocalAgent)):
            self._forget_typing()
        return None if isinstance(agent, Driver) else self._undo

    def _forget_typing_later(self) -> None:
        if self._undo_until is None:  # else what is kept is an earlier request's, and goes at its own time
            self._undo_until = asyncio.get_running_loop().call_later(KEEP_S, self._forget_typing)

    def _forget_typing(self) -> None:
        if self._undo_until is not None:
            self._undo_until.cancel()
        self._undo_until = None
        self._undo = UndoLog()  # not emptied: a call still under way keeps its text in the old one, which goes with it
        if self._authorize is not None:
            self._authorize.undo = None

    def _hold_at_start(self, said_before: str | None) -> None:
        """The user said 停 to the task before it began: it begins held ("继续" lets it go). Or they are speaking now."""
        match said_before:
            case "pause":
                self._voice_hands().pause()
            case "speaking":
                self._voice_hands().soft_hold()

    def _resumed(self) -> None:
        if self._hands_off is not None:
            self._hands_off.started()

    async def _make_way(self) -> None:
        """``_halt`` for the task that begins. A run that ended by itself has told voice so: what is queued waits behind
        the new task."""
        if self._worker is not None and self._worker.done():
            self._worker = None
        await self._halt()
        if self._own_call is not None and not self._own_call.done():  # it may use the same driver
            await asyncio.wait({self._own_call}, timeout=close_app.FIND_TIMEOUT_S)

    async def _halt(self) -> None:
        """End the current run, if any, and wait until its agent has let go.

        The agent is cancelled even when saying "stopped" fails: once the app is gone every event fails, and a run
        left going would carry on to its next model call and its next input with nobody watching."""
        await self._end_run(Run.stopped)

    async def _end_at_start(self) -> None:
        await self._halt()
        self.live.forget()
        self.live.task_ended(False)

    async def _end_run(self, say_ended: Callable[[Run], None]) -> None:
        self._stop_closing()
        worker, self._worker = self._worker, None
        try:
            if self._run is not None:
                self._arbiter.signal(stop())
                say_ended(self._run)
        finally:
            if worker is not None:
                let_go = self._on_run_ending()
                worker.add_done_callback(lambda _: let_go())
                worker.cancel()
                await asyncio.gather(worker, return_exceptions=True)
                if self._driver is not None:
                    self._driver.cancel_pending()
                if self.live is not None:  # also when the worker was cancelled before it began: nothing queued starts
                    self.live.task_ended(False)

    def _halted_early(self, run: Run) -> bool:
        """Whether a stop halted ``run`` as it was read (``arrived``) and has not had its turn: that turn says how the run
        ended. An agent whose call was cut may end by itself before it, which is neither done nor failed."""
        return self._run is run and self._arbiter.stopped and not run.ended

    def _say_end(self, agent: AgentPort, run: Run, answer: str) -> None:
        """Nothing after a stop, which can come with a reason (the microphone failed) that the page shows."""
        if not self._arbiter.stopped:
            self.live.say(SAY_RESULT, _aloud(agent, answer, run.failure), run.asked_for)

    async def _drive(
        self, agent: AgentPort, run: Run, query: str, conversation_id: str, authorize: Authorizer, paused: bool
    ) -> None:
        worker = asyncio.current_task()

        def heard(kind: str, data: dict) -> None:
            self._note_own_input(run, kind, data)
            was_live = not run.ended
            run.heard(kind, data)
            if kind in CALL_ENDED:
                authorize.step_ended(kind, data)
                if not run.ended and (reason := authorize.desktop_blocker()):
                    run.incomplete(reason)
            if was_live and run.ended:
                worker.cancel()

        watchers = []
        if self._task_hands_off and self._mode == "act":
            watchers.append(asyncio.create_task(self._watch(run)))
            if self._pointer_watch is not None:
                watchers.append(asyncio.create_task(self._watch_pointer(run)))
        stopped = finished = False
        result = ""  # of a task that ended by itself, for the voice to say
        try:
            await self._admit_start(authorize, paused)
            authorize.guard_windows = PLATFORM == "win32" and self._mode == "act" and agent is self._agent
            if reason := authorize.desktop_blocker():
                raise NothingSent(reason)
            check = None
            if self._verify_saved_text and agent is self._agent and self._mode == "act" and self._every_app_shown():
                check = saved_text.requested(authorize.app_request)
            if check:
                privacy = self._privacy_changes

                def allowed() -> bool:
                    return (self._run is run and not run.ended and not self._nobody_sees_it and self._arbiter.free
                            and self._mode == "act" and self._every_app_shown() and self._privacy_changes == privacy
                            and self._requests == [run.asked_for])

                if not await self._confirm_local(check.question()):
                    raise NothingSent(Message("failed.unverifiedFile"))
                baseline = await check.observe(True, allowed)
                if baseline != "absent":
                    raise NothingSent(Message(baseline))
            summary = await agent.run(query, conversation_id, heard, authorize)
        except asyncio.CancelledError:
            stopped = True
            raise
        except Exception as error:  # noqa: BLE001 - any agent failure is reported, not raised
            log.error("Agent failed: %s", type(error).__name__)
            stopped = self._halted_early(run)
            if not stopped:
                if authorize.blocked and not run.ended:
                    run.incomplete(authorize.blocked)
                else:
                    run.failed(error)
        else:
            if stopped := self._halted_early(run):
                return
            ended_before = run.ended  # a failure the mapper already reported (a tool error): no answer, not finished
            if not run.ended and (reason := authorize.desktop_blocker()):
                run.incomplete(reason)
                return
            if not run.ended and self._mode == "act" and authorize.app_blocker:
                run.incomplete(authorize.app_blocker)
                return
            if authorize.save and (reason := authorize.save.failure()):
                run.incomplete(reason)
                return
            if not run.ended and authorize.outcome and (reason := authorize.outcome.failure()):
                run.incomplete(reason)
                return
            if not run.ended and self._mode == "act" and (reason := authorize.not_done()):
                run.incomplete(reason)
                return
            if not run.ended and self._mode == "act" and reported_write_failure(authorize.app_request, summary):
                run.incomplete(Message("done.and", summary=Message("failed.agentFailed"), note=summary))
                return
            if check and not run.ended:
                verdict = await check.observe(False, allowed)
                if stopped := self._halted_early(run):
                    return
                if verdict.startswith("failed."):
                    run.incomplete(Message(verdict))
                    return
                summary = Message(verdict)
            run.done(summary, acts=authorize.acts_on_apps)
            if not stopped and not ended_before and run.ended and self._run is run:
                self._last_request = run.asked_for  # ended by itself, with its answer
                finished, result = True, run.hidden(run.noted(summary))
        finally:
            authorize.ended(stopped)
            authorize.undo = None  # only the session has the record now, and forgets it in time
            self._forget_typing_later()
            for watcher in watchers:
                watcher.cancel()
            if self._pointer_watch is not None:
                self._pointer_watch.look_away()
            if self.live is not None:
                self.live.forget()  # what was said about this task is not told to a connection for the next
                self.live.hold_next(self._arbiter.holder in (VOICE, "pause_button"))  # paused, and ended all the same
                self.live.task_ended(finished)  # a request said while it ran starts now, or goes
                self._say_end(agent, run, result)
