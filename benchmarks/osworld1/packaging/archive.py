"""Publish the chunked guest archive and its small host-facing manifest."""
import hashlib
import json
import re
import sys
import tarfile
import tempfile
from pathlib import Path

CHUNK_BYTES = 16 * 1024 * 1024


def validate_tree(root):
    # Every shipped link must resolve inside the payload when it is relocated.
    for path in root.rglob("*"):
        if path.is_symlink():
            link = path.readlink()
            if link.is_absolute() or not (path.parent / link).resolve(strict=True).is_relative_to(root.resolve()):
                raise ValueError(f"non-relocatable link: {path.relative_to(root)}")


def extract_check(archive):
    """Extract as the guest does, with the strict data filter, into private storage or raise."""
    with tarfile.open(archive, "r:gz") as tar:
        tar.errorlevel = 2
        with tempfile.TemporaryDirectory(prefix=".extract-check-", dir=archive.resolve().parent) as scratch:
            for member in tar:
                if member.name != "runtime" and not member.name.startswith("runtime/"):
                    raise ValueError(f"content outside runtime: {member.name}")
                if member.uid or member.gid or not (member.isreg() or member.isdir() or member.issym()):
                    raise ValueError(f"not a root-owned file, directory or link: {member.name}")
                tar.extract(member, scratch, filter="data")
            validate_tree(Path(scratch))



def publish(archive, output, app_commit, sdk_commit, wheel_hash, kit_hash):
    for value, length in ((app_commit, 40), (sdk_commit, 40), (wheel_hash, 64), (kit_hash, 64)):
        if not re.fullmatch(f"[0-9a-f]{{{length}}}", value):
            raise ValueError("invalid input digest")
    if archive.stat().st_size == 0:
        raise ValueError("empty guest archive")
    output.mkdir(exist_ok=True)
    if any(output.iterdir()):
        raise FileExistsError("pack output must be empty")
    chunks = []
    digest = hashlib.sha256()
    with archive.open("rb") as stream:
        while data := stream.read(CHUNK_BYTES):
            name = f"chunk-{len(chunks):04}"
            (output / name).write_bytes(data)
            chunks.append({"file": name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()})
            digest.update(data)
    manifest = {
        "schema": 1, "openskydive_commit": app_commit, "computer_use_commit": sdk_commit,
        "wheel_sha256": wheel_hash, "kit_sha256": kit_hash,
        "archive": {"file": "openskydive-guest.tar.gz", "bytes": archive.stat().st_size, "sha256": digest.hexdigest()},
        "chunks": chunks,
    }
    # The host accepts a pack only once this file exists and its digest matches.
    partial = output / ".manifest.tmp"
    partial.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    partial.replace(output / "manifest.json")


if __name__ == "__main__":
    if sys.argv[1] == "validate":
        validate_tree(Path(sys.argv[2]))
    elif sys.argv[1] == "extract-check":
        if sys.version_info[:2] != (3, 10):  # parity with the Jammy guest's backported tarfile
            raise SystemExit("extract-check must run under Jammy's /usr/bin/python3")
        extract_check(Path(sys.argv[2]))
    else:
        publish(Path(sys.argv[1]), Path(sys.argv[2]), *sys.argv[3:])
