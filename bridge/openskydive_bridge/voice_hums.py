"""Sounds that say nothing, so that a yes right after one still counts (``LiveVoice._came_to_nothing``).

A closed list, in Chinese and English only. It can only keep what the app allowed before the split-sentence rule: a sound that
is missing here makes the app ask again. Left out on purpose, because they can mean no, wait, stop or "what?": "mm-mm",
"uh-uh", "mm", "唔", "哎", "啊", "欸", and every one of them said as a question ("嗯？").
"""

import re
import unicodedata

HUMS = frozenset({
    "嗯",  # thinking, or "I am listening"
    "呃",  # looking for a word
    "um", "uh", "er",  # looking for a word
    "hm", "hmm",  # thinking
    "mhm", "mm hmm",  # "I am listening"
})


def is_hum(text: str) -> bool:
    """Whether ``text`` is one of the sounds and nothing else."""
    plain = unicodedata.normalize("NFKC", text).casefold()
    return "?" not in plain and " ".join(re.findall(r"[^\W_]+", plain)) in HUMS
