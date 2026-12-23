"""Writes latest.json: the version, address and signature of each file an installed app can update itself with.

Usage: update_manifest.py <tag> <folder with the .sig files> [--config src-tauri/tauri.conf.json]
"""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path

RELEASES = "https://github.com/ThinkFlowLab/openSkydive/releases/download"
# The names tauri-plugin-updater looks up, and the files .github/workflows/build.yml attaches to a release.
FILES = {"darwin-aarch64": "openSkydive-macOS.app.tar.gz", "windows-x86_64": "openSkydive-Windows-setup.exe"}
CONFIG = Path(__file__).resolve().parents[1] / "src-tauri" / "tauri.conf.json"


def signed_for(signature: str) -> dict[str, str]:
    """The ``key:value`` fields of a signature's trusted comment, which the signature covers."""
    text = base64.b64decode(signature).decode("utf-8")
    comment = next(line for line in text.splitlines() if line.startswith("trusted comment: "))
    return dict(field.split(":", 1) for field in comment.removeprefix("trusted comment: ").split("\t"))


def signature_of(folder: Path, file: str, version: str) -> str:
    """The file's signature. The app refuses one that names another version, so a release must not have it."""
    signature = (folder / f"{file}.sig").read_text(encoding="utf-8").strip()
    signed = signed_for(signature)
    if signed.get("file") != file:
        raise SystemExit(f"{file}.sig is not for {file}: {signed}")
    if signed.get("version") != version:
        raise SystemExit(f"{file}.sig is not for version {version}: {signed}")
    return signature


def manifest(tag: str, version: str, folder: Path) -> dict[str, object]:
    if tag != f"v{version}":
        raise SystemExit(f"the tag {tag} is not the app's version, {version} (src-tauri/tauri.conf.json)")
    return {
        "version": version,
        "platforms": {
            platform: {"url": f"{RELEASES}/{tag}/{file}", "signature": signature_of(folder, file, version)}
            for platform, file in FILES.items()
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tag")
    parser.add_argument("folder", type=Path)
    parser.add_argument("--config", type=Path, default=CONFIG)
    given = parser.parse_args()
    app_version = json.loads(given.config.read_text(encoding="utf-8"))["version"]
    written = json.dumps(manifest(given.tag, app_version, given.folder), indent=2)
    (given.folder / "latest.json").write_text(written + "\n", encoding="utf-8")
