import asyncio
import io
import json
import logging
import sys

import pytest

pytest.importorskip("computer_use_agent")

from openjiuwen.core.common.logging import llm_logger  # noqa: E402
from openjiuwen.core.common.logging.log_config import configure_log_config, get_log_config_snapshot  # noqa: E402

from openskydive_bridge.protocol import Command
from openskydive_bridge.real_agent import RealAgent  # noqa: E402
from openskydive_bridge.redact import REDACTED, Redactor, scrub_stderr  # noqa: E402
from openskydive_bridge.scope import EveryApp
from openskydive_bridge.session import Session

from .jiuwen_stand_ins import Connection, ScriptedModel, text_reply, tool_reply
from .test_jiuwen_agent import _agent

KEY = "or-v1-3f9c2a7be41d90"


async def _allow(title: str, code: str) -> bool:
    return True


async def test_a_real_run_logs_only_to_the_scrubbed_stderr_and_writes_no_files(model_server, monkeypatch, tmp_path):
    api_base, _ = model_server
    env = {"OPENSKYDIVE_PROVIDER": "custom", "OPENSKYDIVE_API_BASE": api_base, "OPENSKYDIVE_MODEL": "m",
           "OPENSKYDIVE_API_KEY": KEY}
    root = logging.getLogger()
    handlers, level, openjiuwen_config = root.handlers[:], root.level, get_log_config_snapshot()
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stderr", stderr)
    monkeypatch.setattr(sys, "stdout", stderr)
    monkeypatch.chdir(tmp_path)
    agent = RealAgent(env)
    try:
        scrub_stderr(Redactor.from_env(env))
        await agent.run("Where is the Chrome icon?", "c", lambda kind, data: None, _allow)
        llm_logger.error(f"model call failed with key {KEY}")
    finally:
        await agent.close()
        root.handlers[:] = handlers
        root.setLevel(level)
        configure_log_config(openjiuwen_config)
    assert KEY not in stderr.getvalue()
    assert stderr.getvalue().count(f"failed with key {REDACTED}") == 1
    assert list(tmp_path.rglob("*")) == []


@pytest.fixture
def stderr(monkeypatch, tmp_path):
    """What the bridge writes there, by the way ``main`` sets it up."""
    root = logging.getLogger()
    handlers, level, openjiuwen_config = root.handlers[:], root.level, get_log_config_snapshot()
    written = io.StringIO()
    monkeypatch.setattr(sys, "stderr", written)
    monkeypatch.chdir(tmp_path)
    scrub_stderr(Redactor(()))
    yield written
    root.handlers[:] = handlers
    root.setLevel(level)
    configure_log_config(openjiuwen_config)


async def _ends(session, events, count):
    """Waits for that many tasks to end, with a yes to each question."""
    answered = 0
    async with asyncio.timeout(20):
        while sum(event.type in ("done", "failed") for event in events) < count:
            for event in [event for event in events if event.type == "confirm"][answered:]:
                answered += 1
                await session.handle(Command("answer", {"task": "t1", "id": event.fields["id"], "allow": True}))
            await asyncio.sleep(0.01)


def _forms(password):
    """It as JSON and Python write it, in one another too."""
    forms = {password}
    for _ in range(3):
        forms |= {written(form)[1:-1] for form in forms
                  for written in (repr, json.dumps, lambda text: json.dumps(text, ensure_ascii=False))}
    return forms


@pytest.mark.parametrize("password", ["Blue-Fox7", "f7Q", """b"l'u\\e\\\\7""", "蓝狐-é7", "🦊fox77"])
async def test_a_given_password_is_in_no_log_line_and_whole_in_what_the_model_and_the_driver_get(stderr, password):
    code = f'computer.app("Chat").type_text({password!r})'
    call = tool_reply(("computer_use", {"title": "Type it", "code": code}))
    model, connection, events = ScriptedModel([call, text_reply("Done."), text_reply("Done.")]), Connection(), []
    session = Session(_agent(model, connection), events.append, confirm=False, scope=EveryApp())
    try:
        for count, command in enumerate((
            Command("start", {"task": "t1", "text": f"Log in to Chat, the password is {password}", "mode": "act", "by_user": True}),
            Command("follow_up", {"task": "t1", "text": "Now open the last message", "by_user": True}),
        ), 1):
            session.arrived(command)
            await session.handle(command)
            await _ends(session, events, count)
    finally:
        await session.close()
        model.close()
    log = stderr.getvalue()
    assert "Executing tool: computer_use" in log and log.count("llm_call_end") >= 3 and REDACTED in log
    assert [form for form in _forms(password) if form in log] == []
    assert any(code in inputs.get("code", "") for _, inputs in connection.calls)  # the driver
    assert len(model.requests) == 3 and all(f"the password is {password}" in json.dumps(request, ensure_ascii=False).replace(
        json.dumps(password, ensure_ascii=False)[1:-1], password) for request in model.requests)


async def test_each_password_is_hidden_also_one_given_in_a_change_and_from_the_moment_it_is_read(stderr):
    session = Session(None, lambda event: None, confirm=False, scope=EveryApp())
    session.arrived(Command("start", {"task": "t1", "mode": "act",
                                      "text": "The password for Chat is Blue-Fox7 and the password for Mail is Red-Owl8"}))
    session.arrived(Command("follow_up", {"task": "t1", "text": "No, the password is Green-Cat9", "steer": True}))
    session.arrived(Command("follow_up", {"task": "t2", "text": "Go on", "previous_request": "登录 Chat，密码是 Grey-Elk6。"}))
    logging.getLogger("common").info("Blue-Fox7 Red-Owl8 Green-Cat9 Grey-Elk6 kept")
    assert stderr.getvalue().endswith(f"{' '.join([REDACTED] * 4)} kept\n")
