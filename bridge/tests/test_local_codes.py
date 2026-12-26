"""Why the fast local model, or a part of it, is not offered: the words the command line prints, and the code of each sentence."""

import json
import os
import re
from pathlib import Path, PurePosixPath
from types import SimpleNamespace

import pytest

from openskydive_bridge import local_status, screen_stream, screen_text
from openskydive_bridge.local_status import status, stream_effect, watch_unavailable
from openskydive_bridge.locate_model import OnFirstUse, Pinned, Unavailable, choose
from openskydive_bridge.messages import Message

WORDS = Path(__file__).parent / "fixtures" / "local-reasons.json"
HERE = {"version": lambda name: "5.27.1", "installed": lambda name: True, "gpu": lambda: True}
FILE = {"model.bin": Pinned(size=3, sha256="0" * 64)}


def broken_copy(source: Path, target: Path) -> None:
    raise OSError(28, "No space left on device")


def reasons(folder: Path) -> dict[str, str | None]:
    """One reason for each thing that can be in the way, by a name for it."""
    env = {"OPENSKYDIVE_LOCATE_WEIGHTS": str(folder)}
    found = {
        "off": choose({"OPENSKYDIVE_LOCATE": "off"}), "choice": choose({"OPENSKYDIVE_LOCATE_BACKEND": "cuda"}),
        "mlx elsewhere": choose({"OPENSKYDIVE_LOCATE_BACKEND": "mlx"}, system="win32", machine="AMD64", **HERE),
        "no files": choose(env, system="darwin", machine="arm64", **HERE),
        "nothing installed": choose(env, system="darwin", machine="arm64", **HERE | {"installed": lambda name: False}),
        "no gpu, nothing installed": choose(env, system="linux", machine="x86_64", **HERE | {"installed": lambda name: name == "torch", "gpu": lambda: False}),
        "no gpu": choose(env, system="linux", machine="x86_64", **HERE | {"gpu": lambda: False}),
        "old transformers": choose(env, system="win32", machine="AMD64", **HERE | {"version": lambda name: "4.57.6"}),
        "no version": choose(env, system="win32", machine="AMD64", **HERE | {"version": lambda name: None}),
    }
    (folder / "model.bin").write_bytes(b"12345")
    found["wrong files"] = choose(env, system="darwin", machine="arm64", manifest=FILE, **HERE)
    said = {name: one.reason for name, one in found.items() if isinstance(one, Unavailable)}
    assert not any(isinstance(one, OnFirstUse) for one in found.values())
    said["background input"] = watch_unavailable({"OPENSKYDIVE_BACKGROUND_INPUT": "1"}, "win32", True, lambda: 5.0)
    said["no text"] = watch_unavailable({}, "freebsd", False, lambda: 5.0)
    said["no ocr"] = watch_unavailable({}, "linux", False, lambda: 5.0)
    said["on the cpu"] = watch_unavailable({"OPENSKYDIVE_LOCATE_DEVICE": "cpu"}, "darwin", True, lambda: 5.0)
    said["no idle time"] = watch_unavailable({}, "darwin", True, None)
    said["classic"] = local_status.agent_unavailable({"OPENSKYDIVE_AGENT": "classic"})
    said["misspelt"] = local_status.agent_unavailable({"OPENSKYDIVE_AGENT": "jiuwn"})
    said["text read by the driver"] = screen_text.unavailable("darwin")
    helper = folder / "helper"
    said["stream elsewhere"] = stream_effect("win32", screen_stream.offered("sunos"))
    said["stream on wayland"] = stream_effect("linux", screen_stream.offered("linux", env={"WAYLAND_DISPLAY": "w"}))
    said["stream without a display"] = stream_effect("linux", screen_stream.offered("linux", env={}))
    said["helper not built"] = stream_effect("darwin", screen_stream.offered("darwin", helper=helper))
    source, target = (folder / name / "S.app" / "Contents" / "MacOS" / "s" for name in ("from", "to"))
    for each in (source, target):
        each.parent.mkdir(parents=True)
        each.write_text(str(each))
    install = lambda **given: screen_stream.install_helper(source, target, **{"running": lambda path: False, "verify": lambda path: None, "copy": broken_copy} | given)  # noqa: E731
    said["helper in use"] = install(running=lambda path: True)
    said["helper not copied"] = install()
    said["helper changed"] = install(copy=lambda src, dst: dst.mkdir())
    said["helper not ours"] = install(copy=lambda src, dst: dst.mkdir(), verify=lambda path: "it is another program")
    return {name: reason and reason.replace(str(folder), "/F") if type(reason) is str else reason for name, reason in said.items()}


@pytest.fixture
def said(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, str | None]:
    monkeypatch.setitem(__import__("sys").modules, "rapidocr_onnxruntime", None)
    return reasons(tmp_path)


def test_each_reason_reads_as_it_is_printed(said: dict[str, str | None], tmp_path: Path) -> None:
    def printed(reason: object) -> str:  # a path in the test's folder is compared with "/", whatever this system writes
        return re.sub(r"/F\S+", lambda path: path[0].replace(os.sep, "/"), str(reason).replace(str(tmp_path), "/F"))

    assert {name: printed(reason) for name, reason in said.items()} == json.loads(WORDS.read_text(encoding="utf-8"))


def test_each_reason_says_which_sentence_it_is(said: dict[str, str | None]) -> None:
    assert [name for name, reason in said.items() if not isinstance(reason, Message)] == []


def test_the_status_keeps_the_code_and_names_no_user_in_the_text_or_the_values(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_status.Path, "home", lambda: Path("/Users/ann"))
    path = "/Users/ann/Library/x/helper"
    found = status({}, "darwin", backend=SimpleNamespace(), idle=lambda: 5.0, stream=Message("local.helperNotBuilt", path=path, command="scripts/b.sh"))
    assert found["stream"].code == "local.areaSlow" and found["stream"].values["why"].values == {"path": "~/Library/x/helper", "command": "scripts/b.sh"}
    assert "ann" not in json.dumps([found["stream"], found["stream"].say])
    classic = status({"OPENSKYDIVE_AGENT": "classic"}, "darwin", backend=Unavailable("none"))
    assert classic["reason"].code == "local.classic"


def test_a_name_that_shows_only_in_the_whole_sentence_takes_the_code_away(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(local_status.Path, "home", lambda: Path("/Users/ann"))
    gone = local_status.without_user(Message("local.notCopied", path="/Users/bob/s", error="bob may not write"))
    assert "bob" not in gone and "bob" not in json.dumps(gone.say if isinstance(gone, Message) else "")


@pytest.mark.parametrize(("folder", "shown"), [
    ("/Users/ann/.cache/huggingface/hub", "~/.cache/huggingface/hub"), (r"C:\Users\Ann Smith\hub", r"~\hub"), ("/opt/models/x", "…/x"), ("/data", "/data"),
])
def test_a_reason_with_a_folder_keeps_its_code(monkeypatch: pytest.MonkeyPatch, folder: str, shown: str) -> None:
    monkeypatch.setattr(local_status.Path, "home", lambda: PurePosixPath("/Users/ann"))
    said = local_status.without_user(Message("local.noFiles", names="a.json, b.json", folder=folder, guide="https://github.com/x/y/docs/local-model.md#2"))
    assert (said.code, said.values["folder"], said.values["guide"]) == ("local.noFiles", shown, "https://github.com/x/y/docs/local-model.md#2")
