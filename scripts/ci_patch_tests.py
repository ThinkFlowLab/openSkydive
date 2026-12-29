#!/usr/bin/env python3
"""Prints the driver's Python tests that scripts/computer-use-patches adds or changes, one per line, for CI's driver-patches job.

A new patch's tests run without a change to the workflow. Tests under tests/manual need a person or a desktop of their own.
The tests of the Linux driver run on Linux only. Windows lacks their system calls, and some measure times too short for a shared Mac."""

import re
import sys
from pathlib import Path

import computer_use_patches as cup

TEST = re.compile(r"^\+\+\+ b/((?!tests/manual/)(?:\S+/)?test_\w+\.py)$", re.M)


def python_tests(patches: "list[Path]", platform: str) -> "list[str]":
    changes = (patch.read_text(encoding="utf-8").partition("\ndiff --git")[2] for patch in patches)
    paths = {path for text in changes for path in TEST.findall(text)}
    return sorted(path for path in paths if platform == "linux" or "/test_linux_" not in path)


if __name__ == "__main__":
    print("\n".join(python_tests(cup.patches(), sys.platform)))
