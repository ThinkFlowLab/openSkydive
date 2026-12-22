"""What the app is told about the two local speech models."""

import json
import os
import subprocess
import sys

import pytest

from openskydive_bridge import voice_models
from openskydive_bridge.local_words import MODEL_DIR


@pytest.fixture
def folder(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("OPENSKYDIVE_VOICE_MODEL", raising=False)
    monkeypatch.delenv("OPENSKYDIVE_VAD_MODEL", raising=False)
    monkeypatch.setattr(voice_models, "PACKAGES", ("json",))
    folder = tmp_path / ".cache" / "openskydive" / "voice"
    folder.mkdir(parents=True)
    return folder


def test_each_missing_model_counts_until_it_is_there(folder):
    both = {"missing_bytes": voice_models.ASR_BYTES + voice_models.VAD_BYTES, "problem": None}
    assert voice_models.status() == both
    (folder / "silero_vad.onnx").write_bytes(b"weights")
    assert voice_models.status()["missing_bytes"] == voice_models.ASR_BYTES
    (folder / MODEL_DIR).mkdir()
    (folder / MODEL_DIR / "tokens.txt").write_text("a 1")
    assert voice_models.status() == {"missing_bytes": 0, "problem": None}


@pytest.mark.parametrize("variable", ["OPENSKYDIVE_VOICE_MODEL", "OPENSKYDIVE_VAD_MODEL"])
def test_a_path_of_the_persons_own_without_a_model_is_named(folder, monkeypatch, tmp_path, variable):
    monkeypatch.setenv(variable, str(tmp_path / "mine"))
    assert variable in voice_models.status()["problem"]


def test_missing_packages_are_named(folder, monkeypatch):
    monkeypatch.setattr(voice_models, "PACKAGES", ("json", "no_such_package_here"))
    assert "no_such_package_here" in voice_models.status()["problem"]


def test_the_command_prints_the_status_as_one_line(folder):
    ran = subprocess.run([sys.executable, "-m", "openskydive_bridge.voice_models"], env=os.environ, capture_output=True, text=True)
    assert set(json.loads(ran.stdout)) == {"missing_bytes", "problem"}
