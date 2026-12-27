"""Run the Windows dependency patch against an isolated copy of the installed aiohttp."""

import importlib
import importlib.util
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from unittest.mock import patch

import certifi
import pytest

from openskydive_bridge import doctor
from openskydive_bridge.jiuwen_agent import JiuwenAgent
from openskydive_bridge.real_agent import RealAgent
from openskydive_bridge.redact import Redactor

ROOT = Path(__file__).resolve().parents[2]
ENV = {"OPENSKYDIVE_PROVIDER": "ollama", "OPENSKYDIVE_MODEL": "qwen3.5:4b-4k"}


@pytest.fixture(scope="module")
def windows_runtime() -> Iterator[Path]:
    pytest.importorskip("computer_use_agent")
    aiohttp = importlib.util.find_spec("aiohttp")
    assert aiohttp and aiohttp.origin
    with tempfile.TemporaryDirectory(dir=ROOT) as folder:
        runtime = Path(folder)
        shutil.copytree(Path(aiohttp.origin).parent, runtime / "aiohttp", ignore=shutil.ignore_patterns("__pycache__"))
        if sys.platform == "win32":
            setup = ["powershell.exe", "-NoProfile", "-File", str(ROOT / "scripts/patch-windows-runtime.ps1"), runtime.name]
            for _ in range(2):
                subprocess.run(setup, cwd=ROOT, check=True)
        else:
            for change in sorted((ROOT / "scripts/windows-runtime-patches").glob("*.patch")):
                subprocess.run(["git", "apply", f"--directory={runtime.name}", str(change)], cwd=ROOT, check=True)
        yield runtime


def run(runtime: Path, case: str) -> str:
    result = subprocess.run(
        [sys.executable, "-B", __file__, case], cwd=runtime, text=True, capture_output=True, timeout=60,
        env={**os.environ, "PYTHONPATH": os.pathsep.join((str(runtime), str(ROOT / "bridge")))},
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


@pytest.mark.parametrize("case", ["jiuwen", "classic", "doctor"])
def test_bad_windows_certificate_allows_verified_startup(windows_runtime: Path, case: str) -> None:
    output = run(windows_runtime, case)
    if case == "doctor":
        assert json.loads(output.splitlines()[-1])["bundled_certificates"] is True


def test_other_store_errors_propagate(windows_runtime: Path) -> None:
    run(windows_runtime, "other")


def test_healthy_store_keeps_the_system_context(windows_runtime: Path) -> None:
    run(windows_runtime, "healthy")


def exercise(case: str) -> None:
    error = OSError("certificate enumeration failed")
    error.winerror = 5 if case == "other" else -2146881269
    if case == "healthy":
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with patch("ssl.create_default_context", return_value=context) as create:
            assert importlib.import_module("aiohttp.connector")._SSL_CONTEXT_VERIFIED is context
            create.assert_called_once_with()
        return
    with patch.object(ssl.SSLContext, "load_default_certs", side_effect=error):
        if case == "other":
            with pytest.raises(OSError) as exc:
                importlib.import_module("aiohttp.connector")
            assert exc.value is error
            return
        start(case)
        context = sys.modules["aiohttp.connector"]._SSL_CONTEXT_VERIFIED
        assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
        bundled = ssl.create_default_context(cafile=certifi.where())
        assert context.get_ca_certs() and context.get_ca_certs() == bundled.get_ca_certs()


def start(case: str) -> None:
    if case == "doctor":
        result = doctor.probe(False, ENV, importlib.import_module, doctor.send_request)
        assert result.runtime is None, result.runtime
        doctor.report(result, Redactor.from_env(ENV))
    else:
        agent = (JiuwenAgent if case == "jiuwen" else RealAgent)(ENV)
        with patch.object(agent, "_model", side_effect=StopIteration) as build, pytest.raises(StopIteration):
            agent._build()
        build.assert_called_once()


if __name__ == "__main__":
    exercise(sys.argv[1])
