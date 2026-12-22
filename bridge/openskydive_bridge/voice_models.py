"""Whether the two local speech models cloud voice needs are on this computer.

``python -m openskydive_bridge.voice_models`` prints one JSON line, the status.
"""

import importlib.util
import json
import os

from openskydive_bridge.local_words import model_dir
from openskydive_bridge.speech_detect import silero_path

# What docs/live-voice.md has the person fetch for each model.
ASR_BYTES = 134_370_008
VAD_BYTES = 643_854
PACKAGES = ("sherpa_onnx", "numpy", "websockets")


def problem() -> str | None:
    """What fetching the models cannot fix: a path of the person's own with no model in it, or missing packages."""
    for variable, found in (("OPENSKYDIVE_VOICE_MODEL", model_dir), ("OPENSKYDIVE_VAD_MODEL", silero_path)):
        if os.environ.get(variable) and found() is None:
            return f"{variable} is set, but there is no speech model at its path."
    absent = [name for name in PACKAGES if importlib.util.find_spec(name) is None]
    return f"Python packages are not installed: {', '.join(absent)}. See docs/live-voice.md." if absent else None


def status() -> dict[str, int | str | None]:
    missing = sum(size for size, path in ((ASR_BYTES, model_dir()), (VAD_BYTES, silero_path())) if path is None)
    return {"missing_bytes": missing, "problem": problem()}


if __name__ == "__main__":
    print(json.dumps(status()))
