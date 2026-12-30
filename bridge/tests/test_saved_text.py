"""An isolated Notepad destination. The agent claims success even when Save did nothing."""
import asyncio
import os
from pathlib import Path

import pytest

from openskydive_bridge import windows_folders
from .test_instant import _wait_for
from .test_session import Overlay, Scripted

REQUEST = 'Use Notepad to create Desktop/demo.txt containing "hello world"'
CHINESE = '用记事本在桌面新建 demo.txt，写入“hello world”并保存。'


@pytest.fixture
def target(monkeypatch, tmp_path):
    desktop = tmp_path / "Desktop"
    desktop.mkdir()
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(windows_folders, "known_folder", lambda *args: desktop)
    return desktop / "demo.txt"


async def perform(script, words=REQUEST, *, allow=True, mode="act", private=False):
    app = Overlay(Scripted(script))
    app.session._verify_saved_text = True
    try:
        await app.send("start", task="t1", text=words, mode=mode)
        first = await _wait_for(app.events, "confirm", "done", "failed")
        if first.type == "confirm":
            assert "demo.txt" in first.fields["question"]
            if private:
                await app.send("private_mode", on=True)
                await app.send("private_mode", on=False)
            await app.send("answer", task="t1", id=first.fields["id"], allow=allow)
        await asyncio.wait_for(app.session._worker, 3)
        assert len(app.of("confirm")) == int(mode == "act")
        assert "sensitive body" not in str(app.events)
        assert "hello world" not in str(app.events)
        return app.events[-1]
    finally:
        await app.session.close()


@pytest.mark.parametrize("case,code", [
    ("correct", "done.verifiedText"), ("chinese", "done.verifiedText"), ("late", "done.verifiedText"),
    ("wrong", "failed.textMismatch"), ("wrong_folder", "failed.unverifiedFile"),
    ("cancelled", "failed.unverifiedFile"), ("stale", "failed.fileExists"),
    ("denied", "failed.unverifiedFile"), ("refused", "failed.unverifiedFile"),
    ("private", "failed.unverifiedFile"), ("link", "failed.unverifiedFile"),
])
async def test_notepad_result(target, case, code, monkeypatch):
    attempts = []
    if case == "stale":
        target.write_text("hello world", encoding="utf-8")
    if case == "denied":
        def denied(*args):
            raise PermissionError("sensitive body")

        monkeypatch.setattr(windows_folders, "known_folder", denied)

    async def save(emit, authorize):
        attempts.append(1)
        if case == "wrong_folder":
            (target.parent.parent / target.name).write_bytes(b"hello world")
        elif case == "wrong":
            target.write_bytes(b"sensitive body")
        elif case == "late":
            asyncio.get_running_loop().call_later(.06, target.write_bytes, b"hello world")
        elif case == "link":
            other = target.with_name("other.txt")
            other.write_bytes(b"hello world")
            os.link(other, target)
        elif case != "cancelled":
            target.write_bytes(b"hello world")
        return "Saved."

    end = await perform(save, CHINESE if case == "chinese" else REQUEST, allow=case != "refused", private=case == "private")
    assert end.type == ("done" if code.startswith("done.") else "failed")
    assert (end.fields.get("reason") or end.fields.get("summary")).code == code
    assert len(attempts) == int(case not in {"stale", "denied", "refused", "private"})


@pytest.mark.parametrize("mode", ["dry", "guide"])
async def test_preview_never_observes_files(target, mode, monkeypatch):
    def unexpected(*args):
        pytest.fail("read a folder during preview")

    monkeypatch.setattr(windows_folders, "known_folder", unexpected)

    async def preview(*args):
        return "Preview"

    end = await perform(preview, mode=mode)
    assert end.fields["summary"] == "Preview"


@pytest.mark.parametrize("words", [
    'Create Desktop/demo.txt', 'Notepad create Desktop/../demo.txt',
    'Notepad create Desktop/sub/demo.txt', 'Notepad create Desktop/CON.txt',
    'Notepad create Desktop/file.txt:stream', 'Notepad create Desktop/x.txt and delete y.txt',
    '用记事本在桌面新建 a.txt 和 b.txt', 'Notepad create Desktop/demo.txt containing "a" and send it',
])
def test_only_an_explicit_single_notepad_target(words):
    from openskydive_bridge.saved_text import requested

    assert requested(words) is None


async def test_no_text_requested_never_reads_contents(target, monkeypatch):
    from openskydive_bridge import saved_text

    def unexpected(*args):
        pytest.fail("read contents for a metadata-only check")

    monkeypatch.setattr(saved_text, "_open", unexpected)

    async def save(*args):
        target.write_bytes(b"sensitive body")
        return "Saved."

    end = await perform(save, "Notepad create demo.txt on the Desktop")
    assert end.fields["summary"].code == "done.verifiedFile"


async def test_missing_target_gets_only_one_more_look(target, monkeypatch):
    from openskydive_bridge import saved_text

    calls = []
    observe = saved_text.Check._observe

    def counted(self, before, allowed):
        calls.append(before)
        return observe(self, before, allowed)

    monkeypatch.setattr(saved_text.Check, "_observe", counted)

    async def cancel(*args):
        return "Saved."

    end = await perform(cancel)
    assert end.fields["reason"].code == "failed.unverifiedFile"
    assert calls == [True, False, False]


async def test_redirection_stops_before_agent_runs(target, monkeypatch):
    other = target.parent.parent / "Other"
    other.mkdir()
    monkeypatch.setattr(windows_folders, "known_folder", lambda *args: other)

    async def unexpected(*args):
        pytest.fail("started after redirection")

    end = await perform(unexpected)
    assert end.fields["reason"].code == "failed.unverifiedFile"


@pytest.mark.skipif(os.name == "nt", reason="Windows symlinks need special privileges")
async def test_link_after_save_cannot_supply_the_text(target):
    async def link(*args):
        other = target.with_name("other.txt")
        other.write_bytes(b"hello world")
        target.symlink_to(other)
        return "Saved."

    end = await perform(link)
    assert end.fields["reason"].code == "failed.unverifiedFile"


@pytest.mark.parametrize("words", [
    'Use Notepad to create a file named demo.txt on the desktop containing "hello world"',
    'Notepad create Desktop/demo.txt containing hello world.',
    '用记事本在桌面新建一个名为 demo.txt 的文件，写入“hello world”并保存。',
])
def test_literal_is_kept_out_of_the_question_and_repr(words):
    from openskydive_bridge.saved_text import requested

    check = requested(words)
    assert (check.name, check.expected) == ("demo.txt", "hello world")
    assert "hello world" not in repr(check) + check.question()


async def test_access_lost_after_save_is_not_success(target, monkeypatch):
    from openskydive_bridge import saved_text

    def denied(*args):
        raise PermissionError("sensitive body")

    async def save(*args):
        target.write_bytes(b"hello world")
        monkeypatch.setattr(saved_text, "_open", denied)
        return "Saved."

    end = await perform(save)
    assert end.fields["reason"].code == "failed.unverifiedFile"


def test_demo_never_asks_to_check_a_real_file(tmp_path):
    import subprocess
    import sys
    from .test_end_to_end import READS_WITHIN, _command, _lines_until

    log = tmp_path / "demo.log"
    with log.open("wb") as stderr, subprocess.Popen(
        [sys.executable, "-m", "openskydive_bridge", "--fake", "--step-delay", "0"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr,
    ) as bridge:
        try:
            bridge.stdin.write(_command("start", text=REQUEST, mode="act").encode())
            bridge.stdin.flush()
            events = _lines_until(bridge, "done", READS_WITHIN, log)
            assert not any(event["type"] == "confirm" for event in events)
        finally:
            bridge.kill()


async def test_unresolvable_parent_after_save_finishes_as_unverified(target, monkeypatch):
    async def save(*args):
        target.write_bytes(b"hello world")
        resolve = Path.resolve

        def loop(path, *args, **kwargs):
            if path == target.parent:
                raise RuntimeError("Symlink loop")
            return resolve(path, *args, **kwargs)

        monkeypatch.setattr(Path, "resolve", loop)
        return "Saved."

    end = await perform(save)
    assert end.type == "failed"
    assert end.fields["reason"].code == "failed.unverifiedFile"
