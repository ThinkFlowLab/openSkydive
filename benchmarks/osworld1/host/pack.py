"""The local build manifest is the identity of every byte uploaded to a guest."""
import hashlib
import json
import re
from pathlib import Path

DRIVER = "8f79c0b750aa7549c15d9632d83467f9c7c5ea9a"
CHUNK_LIMIT = 16 * 1024 * 1024


def digest(data):
    return hashlib.sha256(data).hexdigest()


def manifest(pack, expected):
    data = (Path(pack) / "manifest.json").read_bytes()
    if len(data) > 1024 * 1024 or digest(data) != expected:
        raise ValueError("pack manifest digest")
    value = json.loads(data)
    if type(value["schema"]) is not int or value["schema"] != 1 or value["computer_use_commit"] != DRIVER:
        raise ValueError("pack schema or driver")
    if not re.fullmatch("[0-9a-f]{40}", value["openskydive_commit"]) or not re.fullmatch("[0-9a-f]{64}", value["wheel_sha256"]):
        raise ValueError("pack source identity")
    chunks = value["chunks"]
    if not isinstance(chunks, list) or not 1 <= len(chunks) <= 1024:
        raise ValueError("pack chunk count")
    for idx, chunk in enumerate(chunks):
        if (chunk["file"] != f"chunk-{idx:04d}" or not re.fullmatch("[0-9a-f]{64}", chunk["sha256"])
                or type(chunk["bytes"]) is not int or not 0 < chunk["bytes"] <= CHUNK_LIMIT):
            raise ValueError("pack chunk descriptor")
    archive = value["archive"]
    if (archive["file"] != "openskydive-guest.tar.gz" or not re.fullmatch("[0-9a-f]{64}", archive["sha256"])
            or archive["bytes"] != sum(chunk["bytes"] for chunk in chunks)):
        raise ValueError("pack archive descriptor")
    return value


def chunks(pack, value):
    archive = hashlib.sha256()
    for chunk in value["chunks"]:
        with (Path(pack) / chunk["file"]).open("rb") as source:
            data = source.read(CHUNK_LIMIT + 1)
        if len(data) != chunk["bytes"] or digest(data) != chunk["sha256"]:
            raise ValueError("pack chunk digest")
        archive.update(data)
        yield chunk["file"], data
    if archive.hexdigest() != value["archive"]["sha256"]:
        raise ValueError("pack archive digest")
