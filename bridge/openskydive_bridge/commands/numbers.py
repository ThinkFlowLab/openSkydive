"""Words that show the numbers on controls, and take them away."""

import re

from .shortcut import sentence

SHOW = sentence(r"show (?:me )?(?:the )?numbers", r"显示(?:数字|编号)")
HIDE = sentence(r"hide (?:the )?numbers", r"隐藏(?:数字|编号)")
