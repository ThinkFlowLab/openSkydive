"""Writes the hashes of the agent's helper files, as they are now, into the driver's two file lists.

The driver unpacks the helper into a folder named after ``manifest.json`` and reuses a folder that is already there
without comparing its files. A helper signed again under an unchanged list would leave the earlier one in use.
Usage: helper_hashes.py <computer_use/_resources>. Prints the files whose hash changed.
"""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, separators=(",", ":")), encoding="utf-8")


def rewrite(resources: Path) -> list[str]:
    backend_path, manifest_path = resources / "backend.json", resources / "manifest.json"
    backend = json.loads(backend_path.read_text(encoding="utf-8"))
    current = {name: {**details, "sha256": sha256(resources / name)} for name, details in backend["files"].items()}
    if current != backend["files"]:
        write(backend_path, {**backend, "files": current})
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    hashes = {name: sha256(resources / name) for name in manifest}
    changed = [name for name in manifest if manifest[name] != hashes[name]]
    if changed:
        write(manifest_path, hashes)
    return changed


if __name__ == "__main__":
    for name in rewrite(Path(sys.argv[1])):
        print(name)
