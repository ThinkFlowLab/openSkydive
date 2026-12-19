"""Check an unpacked guest without contacting a model or accessing a desktop."""
import ctypes
import hashlib
import importlib.metadata
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

os.environ["COMPUTER_USE_PYTHON"] = sys.executable
if sys.version_info[:3] != (3, 12, 12):
    sys.exit("Unexpected guest Python")
import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi, Gio
from computer_use import paths
from computer_use.interaction.read.accessibility._native import require_read_engine
from computer_use_agent import create_agent
from openskydive_bridge.real_agent import RealAgent
# The jiuwen agent (run option agent=jiuwen): its module, the modules its _build imports, and what it takes from
# openJiuwen when it builds, as the product's own doctor lists it (doctor.JIUWEN_BUILD).
from openskydive_bridge.jiuwen_agent import JiuwenAgent
from openskydive_bridge.jiuwen_tools import RunPlanTool
from openskydive_bridge.jiuwen_rails import HintRail, SteeringRail, TimingRail
from openskydive_bridge.jiuwen_local_tools import local_tools
from openskydive_bridge.doctor import JIUWEN_BUILD
from openjiuwen.core.foundation.llm import Model, ModelClientConfig, ModelRequestConfig
from anthropic import AsyncAnthropic

for module, name in JIUWEN_BUILD:
    if not hasattr(importlib.import_module(module), name):
        sys.exit(f"Missing {module}.{name} for the jiuwen agent")
for library in ("libX11.so.6", "libxkbcommon.so.0", "libXss.so.1"):
    ctypes.CDLL(library)
for name, version in (("openjiuwen", "0.1.20.post3"), ("anthropic", "2.11.0"), ("PyGObject", "3.48.2")):
    if importlib.metadata.version(name) != version:
        sys.exit(f"Unexpected {name} version")
# The pack's own modules the standard runtime imports (std_bridge: guest.request, guest_profile; the shipping bridge).
for name in ("guest.request", "guest_profile", "openskydive_bridge.__main__"):
    if importlib.util.find_spec(name) is None:
        sys.exit(f"Missing guest module {name}")
if paths.installed_read_engine_unavailable_reason():
    sys.exit("Compiled read engine unavailable")
require_read_engine()
assets = Path(paths.__file__).parent / "_resources"
meta = json.loads((assets / "backend.json").read_bytes())
if meta["protocol"] != 6 or meta["target"] != "linux-x86_64":
    sys.exit("Unexpected driver identity")
for name, checksum in json.loads((assets / "manifest.json").read_bytes()).items():
    if hashlib.sha256((assets / name).read_bytes()).hexdigest() != checksum:
        sys.exit("Damaged SDK resource")
driver = paths.native_driver()
if Path(driver["command"]).resolve() != Path(sys.executable).resolve():
    sys.exit("Driver selected a different interpreter")
subprocess.run([driver["command"], *driver["args"], "--help"], check=True, stdout=subprocess.DEVNULL, timeout=30)
print("Loaded shipping agents (classic and jiuwen), native Messages client, Rust read engine, GI and protocol 6 Linux driver")
