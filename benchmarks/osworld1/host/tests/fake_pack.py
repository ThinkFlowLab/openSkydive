"""A minimal valid pack for placement tests: one chunk, an archive holding a stand-in interpreter. Local files only."""
import io
import json
import tarfile
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pack import DRIVER, digest  # noqa: E402

STAND_IN = b"#!/bin/sh\n# placement tests only: never run\nexit 1\n"


def make_pack(root):
    pack = root / "pack"
    pack.mkdir()
    with tarfile.open(pack / "archive", "w:gz") as archive:
        entry = tarfile.TarInfo("runtime/bin/python3")
        entry.mode, entry.size = 0o755, len(STAND_IN)
        archive.addfile(entry, io.BytesIO(STAND_IN))
    data = (pack / "archive").read_bytes()
    (pack / "chunk-0000").write_bytes(data)
    descriptor = {"sha256": digest(data), "bytes": len(data)}
    manifest = {"schema": 1, "openskydive_commit": "0" * 40, "computer_use_commit": DRIVER,
                "wheel_sha256": "0" * 64, "archive": {"file": "openskydive-guest.tar.gz", **descriptor},
                "chunks": [{"file": "chunk-0000", **descriptor}]}
    (pack / "manifest.json").write_text(json.dumps(manifest))
    return pack
