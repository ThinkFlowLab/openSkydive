"""Dispatch a single, fully pinned Messages participant version to the standard runtime on its selected model route."""
import hashlib
import json
import os
from pathlib import Path
import sys
import types

HERE = Path(__file__).resolve().parent

def main():
    os.umask(0o077)
    try:
        index = (HERE / "participant.json").read_bytes()
        if len(sys.argv) != 2 or hashlib.sha256(index).hexdigest() != sys.argv[1]:
            raise ValueError("participant placement changed")
        release = json.loads(index)
        mode = os.environ["OSD_TRANSPORT"]
        profile = os.environ["OSD_PROFILE"]
        agent = os.environ["OSD_AGENT"]
        if mode != "standard" or profile not in ("raw", "assisted-v1", "assisted-v2") or agent not in ("jiuwen", "classic"):
            raise ValueError("invalid participant option")
        for path, digest in release["files"].items():
            if hashlib.sha256((HERE / path).read_bytes()).hexdigest() != digest:
                raise ValueError("participant source changed")
        copies = ("model_routes.py", "standard/model_routes.py", "stock/model_routes.py")
        if not set(copies) <= set(release["files"]) or len({release["files"][c] for c in copies}) != 1:
            raise ValueError("participant source changed")  # one route table, checked here and used by the child
        # Run exactly the verified bytes (no import path, no cached bytecode).
        source = (HERE / "model_routes.py").read_bytes()
        if hashlib.sha256(source).hexdigest() != release["files"]["model_routes.py"]:
            raise ValueError("participant source changed")
        model_routes = types.ModuleType("model_routes")
        sys.modules["model_routes"] = model_routes
        exec(compile(source, str(HERE / "model_routes.py"), "exec"), model_routes.__dict__)
        # The routes the placement allows (bound by the participant.json digest in the start argv) are exactly the
        # verified route table's; the run selects one with its route option.
        if release["routes"] != list(model_routes.ROUTES) or os.environ.get("OSD_ROUTE") not in model_routes.ROUTES:
            raise ValueError("unexpected participant model route")
        model_routes.check_identity(os.environ)  # the selected route's exact model, key and API
        env = {name: os.environ[name] for name in ("PATH", "HOME", "LANG", "OSD_API", "OSD_MODEL",
               "OSD_BASE_URL", "OSD_KEY", "OSD_PROFILE", "OSD_AGENT", "OSD_ROUTE") if name in os.environ}
        python = "/usr/bin/python3"
        env["OSD_PINS"] = str(HERE / "pins.json")
        env["OSD_BACKEND"] = "default"
        args = [str(HERE / "standard/acp_agent.py")]
        os.execve(python, [python, "-E", "-s", "-B", *args], env)
    except (KeyError, OSError, TypeError, ValueError):
        sys.stderr.write("Invalid openSkydive participant placement or settings.\n")
        return 2

if __name__ == "__main__":
    sys.exit(main())
