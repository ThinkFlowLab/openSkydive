"""What kind of error a failed tool call ended in, as one of a few fixed words for the run log.

A failed call costs the model one more call, and the driver's log has none of those the bridge refused itself. The run
log holds no user content (run_log.py), so only the word is kept: an error's own text may name an app, a file or a
window. The kinds change nothing in what is run or told to the model.
"""

import re
from typing import Any

from .after_pause import UNSEEN
from .authorizer import SHORTCUT_REFUSED
from .id_ledger import PLANNED_BEFORE, STALE_IDS
from .restart import NO_UNIQUE_MATCH, NOT_FOUND, OLD_NUMBER, RESTARTED, _text

_KINDS = (
    ("stale_number", re.compile(re.escape(STALE_IDS[:40]))),
    ("planned_before_read", re.compile(re.escape(PLANNED_BEFORE[:40]))),
    ("changed_in_pause", re.compile(re.escape(UNSEEN[:60]))),
    ("import_computer_use", re.compile(r"\ANot run: this code uses what .*?`(?:from|import) computer_use\b", re.S)),
    ("import_other", re.compile(r"\ANot run: this code uses what .*?`(?:from|import) ", re.S)),
    ("code_refused", re.compile(r"\ANot run: this code ")),
    ("unknown_argument", re.compile(r"\ANot run: computer_use has no argument ")),
    ("app_not_read_in_time", re.compile(r"\ANot run: openSkydive could not read in time ")),
    ("not_run", re.compile(r"\ANot run")),
    ("app_name", re.compile(f"{NOT_FOUND.pattern}|{NO_UNIQUE_MATCH.pattern}")),
    ("app_restarted", RESTARTED),
    ("app_reference", OLD_NUMBER),
    ("element_reference", re.compile(r"Error: [^\n]*element reference (?:was not observed|expired)")),
    ("window_not_read", re.compile(r"Error: [^\n]*has no delivered input context")),
    ("keyboard_layout", re.compile(r"Error: [^\n]*current keyboard layout")),
    ("unsupported", re.compile(r"Error: [^\n]*(?:backend does not provide|macOS-only)")),
    ("effect_unknown", re.compile(r"Error: [^\n]*effect unknown", re.I)),
    ("receiver_not_ready", re.compile(r"^ComputerUseError: [^\n]*native receiver context is not ready", re.M)),
    # The driver's words for a shortcut it did not send (patches 0066, 0071, 0087, 0088, 0094, 0095), and the bridge's own.
    ("shortcut_not_sent", re.compile(r"^ComputerUseError: [^\n]*(?:shortcut was not sent|the key was not sent|Nothing was pressed: "
                                     r"|a shortcut for the window in front needs)|\A" + re.escape(SHORTCUT_REFUSED), re.M)),
    ("driver", re.compile(r"^ComputerUseError", re.M)),
    ("python", re.compile(r"^(?:NameError|SyntaxError|TypeError|AttributeError|ValueError|KeyError|IndexError)\b", re.M)),
)


def error_kind(result: Any) -> str | None:
    """The kind of a tool result's error; None for a call that did not fail."""
    if isinstance(result, dict):  # a refused call, as jiuwen_tools.skip leaves it
        text = result.get("error")
        if not text:
            return None
        text = str(text)
    elif getattr(result, "success", True) is False:
        text = _text(result).strip()
    else:
        return None
    return next((kind for kind, said in _KINDS if said.search(text)), "other")
