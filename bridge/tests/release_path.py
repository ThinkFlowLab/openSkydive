"""Import this first in a test of a script in qa/release, or of the runner in qa/demo that it starts."""

import sys
from pathlib import Path

QA = Path(__file__).resolve().parents[2] / "qa"
sys.path[:0] = [str(QA / "release"), str(QA / "live"), str(QA / "demo")]
