"""What `openskydive --doctor` asks the bridge's Python: does the agent runtime load, do the model settings
resolve, is the local model offered (``local_status``) and, with --ping, does the model answer. Prints one JSON
line; the app turns it into the report.
"""

import argparse
import ctypes
import importlib
import json
import os
import pkgutil
import subprocess
import sys
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from types import ModuleType
from typing import Callable, Mapping
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener, urlopen

from openskydive_bridge import driver_patches
from openskydive_bridge.failure import reason_for
from openskydive_bridge.messages import Message, sentence_of, with_says
from openskydive_bridge.model_config import (ANTHROPIC_CLIENT, CHATGPT_CLIENT, CHATGPT_TOKEN_VARIABLE, CUSTOM_BASE_VARIABLE, PROVIDER_VARIABLE,
                                              ConfigError, MissingKey, ModelSettings, from_env, for_provider)
from openskydive_bridge.model_proxy import check_proxy, direct
from openskydive_bridge.openjiuwen_shapes import AgentFailed
from openskydive_bridge.real_agent import OPENJIUWEN_LOGS
from openskydive_bridge.redact import Redactor, scrub_tree

Importer = Callable[[str], ModuleType]
Sender = Callable[[Request, float], bytes]

# On X11 the first says when the desktop was last used, and the other two tell your input from the agent's. Without one
# of them hands_off.py misses some of what you do, and only a log says so.
PAUSE_LIBRARIES = ("libXss.so.1", "libXi.so.6", "libXext.so.6")
# The installers' driver folder has the guard of scripts/linux_driver_pythons.py; a checkout's has not.
DRIVER_GUARD = "openskydive_python"
CHECK_DRIVER = f"""import sys
sys.path.insert(0, sys.argv[1])
import {DRIVER_GUARD}
from computer_use_linux.runtime.resources import check_installation
check_installation(6, installed=True)
"""
CHECK_DRIVER_TIMEOUT = 20.0
# computer-use runs the driver on this one, and on the bundled Python, which cannot load it, where this one is too old.
SYSTEM_PYTHON = "/usr/bin/python3"

# Loaded first and configured as real_agent.send_openjiuwen_logs_to_root does: otherwise the modules below
# make openJiuwen write ./logs files.
LOG_CONFIG = "openjiuwen.core.common.logging.log_config"
# The code the app runs, walked module by module: a package such as computer_use_agent resolves what it exports
# only when asked, so importing it alone proves nothing. Of computer_use_native_tools the app loads only .native;
# its other modules are build-time tools that import packages the runtime does not carry.
WALKED = (
    "openskydive_bridge", "computer_use_agent", "computer_use_mcp", "computer_use", "computer_use_native_tools.native",
)
# Packages inside the walked ones that openSkydive's own code does not import, left out of the walk with everything
# below them. computer_use.devices holds optional phone adapters, each needing a package installed on its own
# (harmony_phone needs openjiuwen-computeruse-harmonyos), which the installers do not carry. The driver's tool
# description tells the model how to import harmony_phone; without that package it gets the adapter's own error.
# Re-check this folder when the driver ref (scripts/computer-use.ref) changes.
NOT_WALKED = ("computer_use.devices",)
# A package's __main__ is its program: importing computer_use_mcp.__main__ starts the MCP server on stdin.
ENTRY_POINT = "__main__"
# Packages that code on an agent turn's path imports only inside a function, so the walk never loads them:
# - anthropic: openJiuwen's Anthropic client, which provider anthropic uses (model_config.ANTHROPIC_CLIENT).
# - httpcore: httpx imports it when it builds a client, for every provider.
# - trafilatura: openJiuwen's context engine imports it by name in a try when it compresses HTML; without it the
#   compression is skipped and nothing fails.
CALL_TIME_PACKAGES = ("anthropic", "httpcore", "trafilatura")
# What the jiuwen agent, the default, takes from openJiuwen when it builds (jiuwen_agent.JiuwenAgent._build), each
# a module and a name in it. openjiuwen is not walked, and the installers take its newest release, so a release that
# moved or renamed one of these would pass the walk and fail every task; each is loaded and looked up here.
# tests/test_doctor.py keeps this list in step with _build's imports.
JIUWEN_BUILD = (
    ("openjiuwen.core.context_engine.schema.config", "ContextEngineConfig"),
    ("openjiuwen.core.single_agent", "AgentCard"),
    ("openjiuwen.harness", "DeepAgent"),
    ("openjiuwen.harness.factory", "apply_deep_agent_parts"),
    ("openjiuwen.harness.factory", "resolve_deep_agent_parts"),
)
# The class that gemini_client.GeminiOpenAIClient and chatgpt_client.ChatGPTClient extend, and the methods they override. A
# release that renamed one would leave Google's thought signatures unsent, and Google would refuse every Gemini task after its
# first tool call; a ChatGPT plan's pictures and token would be missing. tests/test_doctor.py keeps these in step with the clients.
OPENAI_BASE = ("openjiuwen.core.foundation.llm", "OpenAIModelClient")
OVERRIDES = {"Gemini": ("_parse_response", "_parse_stream_chunk", "_build_request_params"),
             "ChatGPT": ("invoke", "stream", "_resolved_api_key", "_build_responses_request_body", "_make_responses_transport")}
PING_TIMEOUT = 20.0
PING_MAX_TOKENS = 16


class PingError(RuntimeError):
    """The model's endpoint answered with an error."""

    body: object = None  # the answer's JSON, where failure.reason_for looks for the provider's explanation
    status = 0


@dataclass(frozen=True)
class Ping:
    ok: bool
    reason: str


@dataclass(frozen=True)
class Probe:
    runtime: str | None
    model: str | None
    ping: Ping | None
    # local_status.status: what the jiuwen agent would offer here; None when it could not be told.
    local_model: dict | None = None
    # What openSkydive needs of the Linux packages that apt installs with the .deb, and this system lacks.
    packages: str | None = None


def driver_refusal(python: str, driver: Path) -> str | None:
    """Why ``python`` cannot run the Linux driver in ``driver``, or None. Connects to no desktop."""
    try:
        done = subprocess.run([python, "-I", "-B", "-c", CHECK_DRIVER, str(driver)], stdin=subprocess.DEVNULL,
                              capture_output=True, encoding="utf-8", errors="replace", timeout=CHECK_DRIVER_TIMEOUT)
    except subprocess.TimeoutExpired:
        return f"{python} did not answer within {CHECK_DRIVER_TIMEOUT:g} s"
    except OSError as error:
        return str(error)
    said = done.stderr.strip().splitlines()
    return None if done.returncode == 0 else said[-1] if said else f"exit code {done.returncode}"


def installed_driver_refusal() -> str | None:
    """The same for this installation; None in a checkout, and where computer-use is missing (``runtime_problem`` says so)."""
    try:
        paths = importlib.import_module("computer_use.paths")
    except ImportError:
        return None
    driver = Path(paths.__file__).parent / "_resources" / paths.LINUX_RUNTIME
    if not (driver / f"{DRIVER_GUARD}.py").is_file():
        return None
    return driver_refusal(os.environ.get("COMPUTER_USE_PYTHON") or SYSTEM_PYTHON, driver)


def packages_problem(system: str, load_library: Callable[[str], object], refusal: Callable[[], str | None]) -> str | None:
    """What the driver or pausing for the person needs and this Linux lacks, in words, or None."""
    if system != "linux":
        return None
    problems = [] if (why := refusal()) is None else [Message("setup.helperUnusable", why=why)]
    missing = []
    for name in PAUSE_LIBRARIES:
        try:
            load_library(name)
        except OSError:
            missing.append(name)
    if missing:
        problems.append(Message("setup.mayNotPause", names=", ".join(missing)))
    match problems:
        case [first, second]:
            return Message("local.both", first=first, second=second)
        case [only]:
            return only
        case _:
            return None


def runtime_problem(load: Importer) -> str | None:
    """Why this Python cannot run the agent, or None; sends openJiuwen's logs to the root logger first."""
    try:
        load(LOG_CONFIG).configure_log_config(OPENJIUWEN_LOGS)
    # Without it the walk would make openJiuwen write ./logs files, so the walk does not run.
    except Exception as error:
        return _describe({LOG_CONFIG: _error_text(error)})
    failures = import_failures(WALKED, load)
    for package in CALL_TIME_PACKAGES:
        _load(package, load, failures)
    for module_name, name in JIUWEN_BUILD:
        module = _load(module_name, load, failures)
        if module is not None and not hasattr(module, name):
            failures[f"{module_name}.{name}"] = f"ImportError: cannot import name '{name}' from '{module_name}'"
    _check_openai_base(load, failures)
    if failures:
        return _describe(failures)
    if (python := driver_patches.driver_python()) is not None:
        try:
            driver_patches.require()
        except AgentFailed as error:
            return sentence_of(error)
        reason = driver_patches.helper_problem(python)
    else:
        reason = load("computer_use.paths").installed_backend_unavailable_reason()
    return Message("setup.helperUnusable", why=reason) if reason else None


def _check_openai_base(load: Importer, failures: dict[str, str]) -> None:
    module_name, class_name = OPENAI_BASE
    module = _load(module_name, load, failures)
    if module is None:
        return
    base = getattr(module, class_name, None)
    if base is None:
        failures[f"{module_name}.{class_name}"] = f"ImportError: cannot import name '{class_name}' from '{module_name}'"
        return
    for client, method in ((client, method) for client, methods in OVERRIDES.items() for method in methods):
        if not callable(getattr(base, method, None)):
            failures[f"{module_name}.{class_name}.{method}"] = (
                f"ImportError: openJiuwen's {class_name} has no {method}, which the {client} client overrides")


def import_failures(packages: tuple[str, ...], load: Importer) -> dict[str, str]:
    """Each module of these packages and their subpackages that does not import, with its error."""
    failures: dict[str, str] = {}
    for package in packages:
        _walk(package, load, failures)
    return failures


def _walk(name: str, load: Importer, failures: dict[str, str]) -> None:
    if name in NOT_WALKED:
        return
    module = _load(name, load, failures)
    # A plain module has no search locations; a package's modules are walked below it. A folder without
    # __init__.py is not listed, so it is not walked.
    folders = module.__spec__.submodule_search_locations if module is not None and module.__spec__ is not None else None
    for found in pkgutil.iter_modules(folders or [], f"{name}."):
        if found.name.rpartition(".")[2] != ENTRY_POINT:
            _walk(found.name, load, failures)


def _load(name: str, load: Importer, failures: dict[str, str]) -> ModuleType | None:
    try:
        return load(name)
    # Any error stops the module from loading; it is reported, with its type, not raised.
    except Exception as error:
        failures[name] = _error_text(error)
        return None


def _error_text(error: Exception) -> str:
    return f"{type(error).__name__}: {error}"


def _describe(failures: dict[str, str]) -> str:
    # One line for the --doctor report, the cause first: modules that fail with the same error share it.
    names_by_error: dict[str, list[str]] = {}
    for name, error in failures.items():
        names_by_error.setdefault(error, []).append(name)
    return "; ".join(
        f"{error} (in {names[0]})" if len(names) == 1 else f"{error} (in {len(names)} modules: {', '.join(names)})"
        for error, names in names_by_error.items()
    )


# Provider anthropic goes through the Anthropic client (model_config.ANTHROPIC_CLIENT), whose address is the
# API's root: the ping asks its Messages API, as the agent will, not an OpenAI-style /chat/completions.
ANTHROPIC_VERSION = "2023-06-01"


def _plan_token(env: Mapping[str, str]) -> str:
    return (env.get(CHATGPT_TOKEN_VARIABLE) or "").strip()


def _request(settings: ModelSettings, env: Mapping[str, str]) -> Request:
    headers = {"Content-Type": "application/json"}
    if settings.client_provider == CHATGPT_CLIENT:
        asked = {"model": settings.model, "instructions": "Reply with OK.", "input": [{"role": "user", "content": [{"type": "input_text", "text": "Reply with OK."}]}],
                 "store": False, "stream": True}
        return Request(f"{settings.api_base}/responses", json.dumps(asked).encode(), {**headers, "Authorization": f"Bearer {_plan_token(env)}"})
    key = env[settings.api_key_env].strip() if settings.api_key_env is not None else None
    body = {"model": settings.model, "messages": [{"role": "user", "content": "Reply with OK."}],
            "max_tokens": PING_MAX_TOKENS}
    base = settings.api_base.rstrip("/")
    if settings.client_provider == ANTHROPIC_CLIENT:
        base = base.removesuffix("/v1/messages" if base.endswith("/v1/messages") else "/v1")
        headers["anthropic-version"] = ANTHROPIC_VERSION
        if key is not None:
            headers["x-api-key"] = key
        return Request(f"{base}/v1/messages", json.dumps(body).encode(), headers)
    if key is not None:
        headers["Authorization"] = f"Bearer {key}"
    return Request(f"{base}/chat/completions", json.dumps(for_provider(settings, body)).encode(), headers)


def _ping(settings: ModelSettings, env: Mapping[str, str], send: Sender) -> Ping | None:
    if settings.client_provider == CHATGPT_CLIENT:
        return _ping_plan(settings, env, send) if _plan_token(env) else None  # the app's own check says why there is none
    request = _request(settings, env)
    request.through_gateway = settings.through_gateway
    try:
        answer = send(request, PING_TIMEOUT)
    except OSError as error:
        return _unreached(settings, error)
    except PingError as error:
        return Ping(ok=False, reason=reason_for(error))
    return Ping(ok=True, reason="") if _is_chat_answer(answer, settings.client_provider == ANTHROPIC_CLIENT) else _no_answer(settings, answer)


def _unreached(settings: ModelSettings, error: OSError) -> Ping:
    return Ping(ok=False, reason=Message("setup.unreached", address=settings.api_base, why=reason_for(error)))


def _no_answer(settings: ModelSettings, answer: bytes) -> Ping:
    said = answer[:200].decode(errors="replace")
    unexpected = Message("setup.noChatAnswer", address=settings.api_base, answer=said)
    reason = reason_for(PingError(str(unexpected)))
    # An answer that names no known failure is told in its first line.
    return Ping(ok=False, reason=reason if isinstance(reason, Message) else Message(unexpected.code, address=settings.api_base, answer=said.split("\n")[0].strip()).worded(reason))


def _ping_plan(settings: ModelSettings, env: Mapping[str, str], send: Sender) -> Ping | None:
    try:
        from openskydive_bridge.chatgpt_client import refusal, refusal_in  # openJiuwen: the build's checks import this module without it
    except ImportError:
        return None  # the line about the agent's runtime says what is missing
    try:
        answer = send(_request(settings, env), PING_TIMEOUT)
    except OSError as error:
        return _unreached(settings, error)
    except PingError as error:
        return Ping(ok=False, reason=reason_for(refusal(error.status, error.body, settings.model)))
    for event in _events(answer):
        if (why := refusal_in(event, settings.model)) is not None:
            return Ping(ok=False, reason=reason_for(why))
        if event.get("type") == "response.completed":
            return Ping(ok=True, reason="")
    return _no_answer(settings, answer)


def _events(answer: bytes) -> list[dict]:
    """The events of a streamed answer."""
    found = [_json(line.removeprefix(b"data:").decode(errors="replace")) for line in answer.split(b"\n") if line.startswith(b"data:")]
    return [event for event in found if isinstance(event, dict)]


def _is_chat_answer(answer: bytes, messages_api: bool = False) -> bool:
    try:
        reply = json.loads(answer)
    except ValueError:
        return False
    if not isinstance(reply, dict):
        return False
    if messages_api:
        return reply.get("type") == "message" and isinstance(reply.get("content"), list)
    return bool(reply.get("choices"))


def local_model(env: Mapping[str, str], load: Importer) -> dict | None:
    """``local_status.status`` here, or None when the bridge's own code does not load."""
    try:
        return load("openskydive_bridge.local_status").status(env)
    # Reported as unknown, not raised: the runtime line says what is broken.
    except Exception:
        return None


def probe(ping: bool, env: Mapping[str, str], load: Importer, send: Sender) -> Probe:
    runtime = runtime_problem(load)
    found = local_model(env, load) if runtime is None else None
    # Demo is scripted: no model settings to resolve and nothing to ping.
    if (env.get(PROVIDER_VARIABLE) or "").strip().lower() == "demo":
        return Probe(runtime=runtime, model=None, ping=None, local_model=found)
    try:
        settings = from_env(env)
    except MissingKey as error:
        # A missing key is the app's own check; a custom endpoint's address belongs to the model settings.
        model = sentence_of(error) if error.variable == CUSTOM_BASE_VARIABLE else None
        return Probe(runtime=runtime, model=model, ping=None, local_model=found)
    except ConfigError as error:
        return Probe(runtime=runtime, model=sentence_of(error), ping=None, local_model=found)
    return Probe(runtime=runtime, model=None, ping=_ping(settings, env, send) if ping else None, local_model=found)


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *_):
        return None


def _open(request: Request, timeout: float):
    past_proxy = [ProxyHandler({})] if direct(request.full_url) else []
    if getattr(request, "through_gateway", False):
        return build_opener(_NoRedirect(), *past_proxy).open(request, timeout=timeout)
    return build_opener(*past_proxy).open(request, timeout=timeout) if past_proxy else urlopen(request, timeout=timeout)


def _post_through(proxy: str, request: Request, timeout: float) -> bytes:
    """``send_request`` through a proxy urllib cannot use."""
    from openskydive_bridge.socks_post import post  # httpx: the build's checks import this module without it

    answer = post(request, proxy, timeout, follow_redirects=not getattr(request, "through_gateway", False))
    if not answer.is_success:
        raise _refused(answer.status_code, answer.text)
    return answer.content


def _refused(status: int, text: str) -> PingError:
    refused = PingError(f"HTTP {status}: {text[:500]}")
    refused.status, refused.body = status, _json(text)
    return refused


def send_request(request: Request, timeout: float) -> bytes:
    if proxy := check_proxy(request.full_url):
        return _post_through(proxy, request, timeout)
    try:
        with _open(request, timeout) as response:
            body: bytes = response.read()
            return body
    except HTTPError as error:
        raise _refused(error.code, error.read().decode(errors="replace")) from error


def _json(text: str) -> object:
    try:
        return json.loads(text)
    except (ValueError, RecursionError):  # RecursionError: brackets nested too deep
        return None


def report(result: Probe, redactor: Redactor) -> None:
    fields = {name: with_says(field, redactor.scrub) if isinstance(field, dict) else field for name, field in asdict(result).items()}
    print(json.dumps(scrub_tree(with_says(fields, redactor.scrub), redactor.scrub)))


def main() -> None:
    parser = argparse.ArgumentParser(description="Reports on the agent runtime and the model, as one JSON line.")
    parser.add_argument("--ping", action="store_true", help="send the model one short request")
    found = probe(parser.parse_args().ping, os.environ, importlib.import_module, send_request)
    packages = packages_problem(sys.platform, ctypes.CDLL, installed_driver_refusal)
    report(replace(found, packages=packages), Redactor.from_env(os.environ))


if __name__ == "__main__":
    main()
