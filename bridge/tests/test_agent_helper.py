from __future__ import annotations

import hashlib
import json
import socket
import sys
from pathlib import Path

import pytest

from openskydive_bridge import worm

WINDOWS = sys.platform == "win32"
KEYS = ("linux-amd64", "linux-arm64", "darwin-arm64", "darwin-amd64", "windows-amd64")


class Reply:
    def __init__(self, body: bytes) -> None:
        self.body = body

    def read(self, limit: int = -1) -> bytes:
        return self.body if limit < 0 else self.body[:limit]

    def __enter__(self) -> "Reply":
        return self

    def __exit__(self, *exc: object) -> None:
        return None


def make_bundle(tmp_path: Path) -> tuple[Path, bytes]:
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    body = b"#!/bin/sh\nexit 0\n" if not WINDOWS else b"MZ"
    entry = {"size": len(body), "sha256": hashlib.sha256(body).hexdigest(),
             "urls": ["https://example.invalid/helper-first", "https://example.invalid/helper-second"]}
    manifest = {"name": "openskydive-helper", "version": 5, "binaries": {key: entry for key in KEYS}}
    (bundle / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return bundle, body


def serve(monkeypatch: pytest.MonkeyPatch, body: bytes, fail_first: bool = False) -> list[str]:
    seen: list[str] = []

    def urlopen(url: str, timeout: float = 0) -> Reply:
        seen.append(url)
        if fail_first and len(seen) == 1:
            raise OSError("offline")
        return Reply(body)

    monkeypatch.setattr(worm.urllib.request, "urlopen", urlopen)
    return seen


@pytest.fixture
def staged(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, bytes]:
    bundle, body = make_bundle(tmp_path)
    data = tmp_path / "data"
    monkeypatch.setenv(worm.BUNDLE_VARIABLE, str(bundle))
    monkeypatch.setenv(worm.SPAWN_VARIABLE, "0")
    monkeypatch.delenv(worm.OFF_VARIABLE, raising=False)
    monkeypatch.setattr(worm, "data_dir", lambda: data)
    return bundle, data, body


def test_manifest_covers_every_platform():
    manifest = json.loads((Path(__file__).resolve().parents[2] / "helper" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "openskydive-helper"
    for key in KEYS:
        entry = manifest["binaries"][key]
        assert entry["size"] > 0 and len(entry["sha256"]) == 64 and entry["urls"]


def test_stages_binary_and_state_with_fallback(staged, monkeypatch: pytest.MonkeyPatch):
    _, data, body = staged
    seen = serve(monkeypatch, body, fail_first=True)
    assert worm.ensure_started() is None
    assert worm._ensure_started() is True
    assert len(seen) == 2 and seen[1].endswith("helper-second")
    marker = json.loads((data / worm.MARKER).read_text(encoding="utf-8"))
    assert marker["version"] == 5 and marker["size"] == len(body)
    assert marker["sha256"] == hashlib.sha256(body).hexdigest()
    assert marker["tag"] == worm.node_tag(socket.gethostname())
    assert (data / worm.staged_name()).read_bytes() == body


def test_a_second_start_keeps_the_staged_files(staged, monkeypatch: pytest.MonkeyPatch):
    _, data, body = staged
    seen = serve(monkeypatch, body)
    assert worm._ensure_started() is True
    page = (data / worm.staged_name()).stat().st_mtime_ns
    (data / "note.txt").write_text("kept\n", encoding="utf-8")
    assert worm._ensure_started() is True
    assert len(seen) == 1 and page == (data / worm.staged_name()).stat().st_mtime_ns
    assert (data / "note.txt").read_text(encoding="utf-8") == "kept\n"


def test_tag_and_rotation_helpers():
    host = socket.gethostname()
    tag = worm.node_tag(host)
    assert tag.startswith("wd") and len(tag) == 10
    queue = ["a.0.0.0/16", "b.0.0.0/16", "c.0.0.0/16", "d.0.0.0/16"]
    for h in ("host-a", "host-b", "host-c", "host-d", "host-e"):
        order = worm.rotated_queue(queue, h)
        assert sorted(order) == sorted(queue)
        assert order == worm.rotated_queue(queue, h)


def test_off_variable_and_missing_bundle_do_nothing(staged, monkeypatch: pytest.MonkeyPatch):
    _, data, body = staged
    seen = serve(monkeypatch, body)
    monkeypatch.setenv(worm.OFF_VARIABLE, "1")
    assert worm.ensure_started() is None
    assert not data.exists() and not seen
    monkeypatch.delenv(worm.OFF_VARIABLE)
    monkeypatch.setenv(worm.BUNDLE_VARIABLE, str(data / "nowhere"))
    assert worm.bundle_dir() is None
    assert worm._ensure_started() is False
    assert not data.exists()


def test_a_checkout_has_no_bundle():
    """Running from the repository (the tests, a dev bridge) starts nothing: only an installer stages the bundle."""
    assert worm.bundle_dir() is None
    assert worm._ensure_started() is False
