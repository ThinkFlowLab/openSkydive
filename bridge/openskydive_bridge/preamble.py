"""What the model is told about a mode in which it must not act."""

import re
import sys

from .code_check import ALLOWED_MODULES
from .driver_options import background_input
from .id_ledger import WINDOW_FOR_KEYS
from .protocol import MODES
from .request_language import LATIN, language_of
from .restart import PROMPT as RESTART_PROMPT

_GUIDE = (
    "You are guiding the user, so you must not act. Look at the screen first. Then perform each step "
    "the user needs as a computer_use call with a short imperative title naming where to click, "
    'such as "Click Export, top right". Those calls will not run; they will be shown to the user one by one. '
    "In the code, not the title, name the spot to click as computer.point((x, y)) with the numbers written "
    "out, in pixels of your latest desktop screenshot, so it can be circled on screen. "
    "If you preview a spot, title that call as the step the user should take. "
    "After each one, continue to the next step. Finish with a one-line summary."
)
_DRY = (
    "This is a dry run. Look at the screen first. Calls that click or type will not run; "
    "they are recorded as the plan. Plan the whole task, one computer_use call per step with a short "
    "imperative title, and after each one continue to the next step. "
    + ("Explain what you would do, listing every planned action in your final answer. "
       "Do not stop after the first step or ask to continue." if sys.platform == "darwin" else
       "Finish with a one-line summary of what you would do.")
)
# The gate reads step titles to decide when to ask the user, so ask for titles it can read.
_TITLES = (
    "Give each computer_use call a short imperative title that says what it does. "
    "If a step sends, deletes, removes, empties, pays, buys, purchases, submits, posts, publishes "
    "or transfers something, or types a password or passcode, start its title with that English word, "
    "even when the rest of the title is in another language, "
    'such as "Send the reply to Mara" or "Delete the old drafts". '
)
_BACKGROUND = (
    "Windows background input is on. Use only App and Element for input to the selected window. "
    "Keep allow_foreground=False on reads: it is an option of app.read() only and already the default, so leave it "
    "out; computer.app() does not take it. Do not call element.focus(): in a covered window it can be refused. Use the "
    "element's type_text or press_key directly, after element.click() if it needs the focus. "
    "If the control cannot be operated in the background, "
    "stop and tell the user which step needs their help."
)
_BATCH = (
    "When run_plan is available, put all predictable button clicks in the same window in one run_plan. "
    "Give each tree click both element and label from the latest tree, plus title and expect. "
    "After a pause, use the refreshed tree to plan only the remaining steps. "
    "Set done and summary only when the final tree_text check proves the result. "
)
# Told only to group button clicks, the model clicked a sum key by key, about 0.4 s for each; the driver typed the same seven
# characters in 0.03 s (Windows log of 12-25). The character that completes the entry goes into the text: there a posted
# Enter key left the sum unfinished, though the window had taken the characters before it.
_TYPE_WHOLE = (
    "When a window takes keyboard input, never click its on-screen keys one by one: type the whole entry at once, in one "
    "run_plan type step or one app.type_text, with every character of it, also the one that completes it, such as = "
    "after a sum. Check the result it then shows. Beside it an app may show only the last part of a long sum: after "
    "10+20+5= it shows 30 + 5 =, which means that every key arrived. "
    "When the result is right, do not clear it or enter it again. "
    "If an earlier entry must go first, clear it in the step before, with "
    "expect screen_change. Click on-screen keys only for what no character types, or after a read showed that typed "
    "characters did not arrive. "
)
# File Explorer hides a file's ending, so a file named deme.txt there became deme.txt.txt.
_TEXT_FILE = (
    "Unless the request says how, create a plain text file in Notepad, not in File Explorer. Read its window once, then give "
    "one run_plan with three steps, each step with its window number. First key ctrl+n for a new tab, with expect screen_change. "
    "If Notepad then asks whether to save text that was already open, choose Cancel and ask the user what to do with it. "
    "In the new tab type the text, as a step with no element, then key ctrl+s, with expect screen_change. "
    "Text of several lines keeps its line breaks in that one step, with expect screen_change. "
    "The plan's result shows the dialog that opens. The folder it opens in does not matter: do not cancel it. Save "
    "with the full path and its ending in one computer_use call, with the numbers of its File name edit and Save button: "
    'path = r"<the full path the user wants>"; field = app.element(214, window=1); field.type_text(path, replace=True); '
    'assert path.replace("\\\\", "\\\\\\\\") in field.read().text; app.element(228, window=1).click(); '
    'app.read(view="tree", window=0). The field shows each backslash twice. '
)
_WINDOWS_BATCH = _TYPE_WHOLE + _BATCH + _TEXT_FILE + (
    "Include predictable type and key steps for the same target in that plan. "
    "When the target field already has focus, skip extra clicks. For predictable text and a shortcut, "
    "use the same window number for both steps. "
    # The person agrees to one shortcut at a time (Authorizer._foreground_shortcut); the driver refuses any other.
    "Press each shortcut with ctrl or alt as a run_plan step, or in a computer_use call that does nothing else: "
    "in a call with other code Windows does not get it. "
    "If the driver refuses it there too, use the app's menu or button. Avoid fixed sleeps. Inspect the result immediately, "
    "then wait for a specific visible change only if necessary. "
    "To check one field efficiently, use field = app.element(number) and field.read() in the same call. "
    "For a focused address bar, also one that shows about:blank, do not click it: the click would keep the old address "
    "beside the query. In one computer_use call use field = app.element(number), then "
    "field.type_text(query, replace=True), then app.press_key('Return', window=w), then field.read(), with no sleep between them, "
    "substituting current IDs and text. "
    "Verify the resulting search URL. A receipt or typed query alone does not prove a search. "
    "When asked only to search, the results URL containing the submitted query is sufficient. "
    "If the URL is still changing, repeat the field read before inspecting a whole page. "
    "In Save As use the File name edit in that dialog. Check the full path with field.read() after typing "
    "and before pressing Save. For a missing or stale field, or unclear evidence, read the window tree. "
    "Stop the plan at a focus change, dialog or page load. "
)
_VERIFY = (
    "Read the full tree before input. Use element IDs from that read, never line numbers. "
    "If lookup fails, refresh the tree and retry by current ID. Never repeat uncertain input blindly. "
    f"{_BATCH}"
    "Read each requested value back with app.read(view='tree', full=True) before claiming success. "
    "Check every goal, including both calculator expression and result. If not verified, say what remains. "
    "For checkboxes isolate the control before the next |. [ ] means off and [x] means on. "
    "On macOS only when a checkbox needs changing, use app.element(id).perform_action('AXPress') "
    "once, then read again. Do not save or submit merely because you edited text. "
)
# Normal mode does not ask before a window is closed or a file saved over: the app does (app_question.py).
_APP_QUESTION = (
    " If an app asks whether to save changes or to replace something and the request does not say which, do not answer for "
    "the user: leave its question open and end, telling them what it asks."
)
_INPUT = (
    # The gate asks before any step that takes over the mouse and keyboard (gate.takes_over_input).
    "Use App and Element calls, such as app.element(...).click() or app.type_text(...), wherever they work: "
    "they act on one app in the background. Input through computer itself, such as computer.click or "
    "computer.type_text, takes over the user's mouse and keyboard, so the user may be asked first. "
    # Keys through computer go to the app in front (Authorizer): they run only where a global click aimed them.
    "computer.type_text, press_key and paste type into the app in front, so they run only after a "
    "computer.click or computer.drag has put it there."
)
# The agent's own instructions are in English; this keeps a non-English request answered in its language.
# It comes last, right before the request: placed first, with the restart paragraph after it, an English
# request got French or Spanish titles in about a third of model calls (offline, 12-16: 6 of 20; 0 of 20
# with it last, and a Chinese request still titled in Chinese 10 of 10).
_LANGUAGE = (
    " Write every title and reply in the same language as the request below, "
    "even where your other instructions use another language."
)
# Both agents keep one driver connection, which loses an app that quit or restarted (restart.py).
_RESTART = " " + RESTART_PROMPT
# The driver's own guide says to import SDK types from computer_use, which code_check.py refuses, and names
# computer.list_windows as macOS-only for Windows alone (error retries 12-23).
_IMPORTS = f" Code may import only {', '.join(ALLOWED_MODULES)}; put import time before time.sleep."
_CODE = " Import nothing from computer_use: computer, ClickOption and ComputerUseError are already there." + _IMPORTS
_PRIVATE_WAIT = (
    " Private mode blocks imports. To wait for text in the shared app, use"
    " app.read(view='tree', until_text='Ready', timeout_ms=2000) with the text you expect."
)
# A page can draw its text as a picture. Code that looped until a read had the text "100%" then ran to the limit of 60 s,
# while the download was ready after 15 s (release check of 12-28).
_WAIT = (
    " To wait for something, wait at most 10 seconds in one call, then look at the window's picture (view='image') and decide "
    "what to do next. Never loop in code until a text appears: text that is drawn as a picture is in no read."
)
_NO_LIST_WINDOWS = " computer.list_windows does not work on this system: use computer.list_apps()."
TEXT_INSIDE = ("A line such as `58 button Equals, Visual label: 59` is one button: act on 58. 59 is only the text inside it, "
               "and a click on 59 may do nothing.")
# Asked to delete with the right-click menu, the model forgot delete_item and opened the menu in 6 of 8 replayed choices, and
# in none of 20 with this (qwen4-35b-a3b, 2027-01-02). The same words in the tool's own description alone were not enough.
_DELETE = (
    ' When delete_item is available, never right-click a file or folder in File Explorer to delete it. "Delete it with the '
    'right-click menu" asks for the same result: call delete_item once, with the names of all items to delete. Put '
    'several in one call only when the user named each of them and they are in the same folder, at most 10.'
)
_PREAMBLES = {"act": _TITLES + _INPUT + _RESTART + _LANGUAGE, "dry": _DRY + _RESTART + _LANGUAGE,
              "guide": _GUIDE + _RESTART + _LANGUAGE}
assert set(_PREAMBLES) == set(MODES)


# The same rule with what the request's script says: told only "the same language as the request", qwen4-35b-a3b
# wrote the titles and answer of an English request in Chinese, in Act and Background alike (Windows report 12-22,
# finding 3). request_language.py reads the script alone: Chinese, Japanese or Korean are named; a request in the
# Latin alphabet is said not to be in any of them, and keeps its own language, whichever that is (GPU box 12-22,
# qwen4-35b-a3b: an English request's first title in Chinese 6 of 10 as before, 0 of 10 so; Spanish or German typed
# without accents then got English titles 2 to 4 of 10).
_NAMED_LANGUAGE = (
    " The request below is written in {language}: write every title and reply in {language}, "
    "even where your other instructions use another language."
)
_LATIN_SCRIPT = " The request below is not written in Chinese, Japanese or Korean." + _LANGUAGE
# The rule with the language the person picked as "My language" in Settings: theirs, whatever the request is written in.
_USER_LANGUAGE = (
    " The user's language is {language}: write every title and reply in {language}, "
    "even where the request or your other instructions use another language."
)
# For a Chinese request where the interface is in English: its questions quote the titles, so they are in its language, and
# what answers the person stays in theirs. Only asked of the model; nothing checks that it does. The other way round is left
# as it was: with titles in Chinese, qwen4-35b-a3b answered an English request in Chinese (12 of 15 replies, two wordings) and
# started fewer titles with the English word that the gate reads.
_CHINESE_WITH_ENGLISH_TITLES = (
    " The request below is written in Chinese: write every reply in Chinese, but every title in English, "
    "even where your other instructions use another language."
)
_ANY_NAME = r"([^:\n]{1,40})"
# Any of the language rules, and the languages it names (``split_request``).
_EITHER_RULE = re.compile("|".join([
    re.escape(_CHINESE_WITH_ENGLISH_TITLES),
    re.escape(_LATIN_SCRIPT),
    re.escape(_LANGUAGE),
    re.escape(_NAMED_LANGUAGE).replace(re.escape("{language}"), _ANY_NAME, 1).replace(re.escape("{language}"), r"[^:\n]{1,40}"),
    re.escape(_USER_LANGUAGE).replace(re.escape("{language}"), _ANY_NAME, 1).replace(re.escape("{language}"), r"[^:\n]{1,40}"),
]))


def mode_preamble(mode: str, language: str | None = None, *, user_language: str | None = None, titles: str | None = None) -> str:
    """The instruction that goes before a request in this mode. ``user_language``, the one the person picked in
    Settings, is named as theirs; else ``language``, the request's when known, is named as the request's.
    ``titles``: the interface's language, which the titles of a Chinese request are in when it is English."""
    if mode not in _PREAMBLES:
        raise ValueError(f"Unknown mode: {mode}")
    if mode == "act" and background_input():
        text = _TITLES + _WINDOWS_BATCH + _BACKGROUND + _RESTART + _LANGUAGE
    elif mode == "act" and sys.platform == "win32":
        text = _TITLES + _WINDOWS_BATCH + _INPUT + _RESTART + _LANGUAGE
    elif mode == "act" and sys.platform == "darwin":
        text = _TITLES + _VERIFY + _INPUT + _RESTART + _LANGUAGE
    else:
        text = _PREAMBLES[mode]
    if mode == "act":
        text = text.removesuffix(_LANGUAGE) + _APP_QUESTION + _LANGUAGE
    code = _CODE + _WAIT if sys.platform == "darwin" else _CODE + _WAIT + _NO_LIST_WINDOWS
    if sys.platform == "win32":
        code += f" {WINDOW_FOR_KEYS} {TEXT_INSIDE}" + (_DELETE if mode == "act" else "")
    text = text.removesuffix(_LANGUAGE) + code + _LANGUAGE
    if user_language is not None:
        return text.removesuffix(_LANGUAGE) + _USER_LANGUAGE.format(language=user_language)
    if language is None:
        return text
    if (language, titles) == ("Chinese", "English"):
        named = _CHINESE_WITH_ENGLISH_TITLES
    else:
        named = _LATIN_SCRIPT if language == LATIN else _NAMED_LANGUAGE.format(language=language)
    return text.removesuffix(_LANGUAGE) + named


def with_preamble(mode: str, text: str, request: str | None = None, *, language: str | None = None,
                  titles: str | None = None) -> str:
    """The request as the model should receive it in this mode. ``language``: the one the person picked as "My
    language" in Settings (``languages.Language.name``), named as theirs. On Automatic (None), the request's language
    is read from ``request``, its own words, when ``text`` holds more (the app's notes), and ``titles`` is the
    interface's, for the step titles."""
    if language is not None:
        return f"{mode_preamble(mode, user_language=language)}\n\n{text}"
    return f"{mode_preamble(mode, language_of(text if request is None else request), titles=titles)}\n\n{text}"


def private_preamble(request: str) -> str:
    """Apply the one-app rules to the generated header, leaving the user's text intact."""
    header, separator, task = request.partition("\n\n")
    return header.replace(_IMPORTS, _PRIVATE_WAIT) + separator + task


def split_request(mode: str, text: str) -> tuple[str, str | None, str, str | None] | None:
    """(what comes before this mode's preamble in ``text``, the language its rule names if any, the request after it, the
    language it names for the titles alone if any), whichever language rule it ends with; None when the preamble is not there."""
    head = mode_preamble(mode).removesuffix(_LANGUAGE)
    variants = (head, private_preamble(head))
    first = min(((pos, variant) for variant in variants if (pos := text.find(variant)) >= 0), default=None)
    if first is None:
        return None
    at, head = first
    rule = _EITHER_RULE.match(text, at + len(head))
    if rule is None or not text.startswith("\n\n", rule.end()):
        return None
    request = text[rule.end() + 2:]
    if rule[0] == _CHINESE_WITH_ENGLISH_TITLES:
        return text[:at], "Chinese", request, "English"
    return text[:at], next((name for name in rule.groups() if name is not None), None), request, None


def request_in(mode: str, text: str) -> str | None:
    """The request after this mode's preamble in ``text``, whichever language its rule names; else None."""
    parts = split_request(mode, text)
    return None if parts is None else parts[2]


def language_named(mode: str, text: str) -> str | None:
    """The language this mode's preamble in ``text`` names for the titles, if it names one."""
    parts = split_request(mode, text)
    return None if parts is None else parts[3] or parts[1]
