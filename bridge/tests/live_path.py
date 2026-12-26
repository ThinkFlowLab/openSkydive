"""Import this first in a test of a script in qa/live."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "qa" / "live"))
