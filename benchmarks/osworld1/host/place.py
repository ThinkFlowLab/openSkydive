"""The host part of a standard placement (place_standard.py): this checkout's pack reader and route table, the pack's
identity and the attestation key's digest. The original stock OSWorld transport that this entry once started has been
removed; the folder keeps its name, stock/, because the standard runtime's pins (std_common.read_pins) and dispatch.py's
route-table copies name it."""
import json
import os
import shutil
import stat
import sys
import tempfile
from pathlib import Path

# Run as documented with `python3 -I`, which leaves the script's own folder off sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack import chunks, digest, manifest  # noqa: E402

HERE = Path(__file__).resolve().parent
TRANSPORT = HERE.parent / "transport"
HOST_FILES = ("pack.py",)  # std_common.pack_archive loads stock/pack.py by its pinned digest


def read_key(path, owner):
    """The host-private attestation key (formerly host/supervisor.py's read_key, unchanged)."""
    # The host's private workspace and root's /etc directory are provisioned out of band.
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != owner or stat.S_IMODE(info.st_mode) != 0o400
                or info.st_nlink != 1 or info.st_size != 32):
            raise ValueError("unprotected attestation key")
        data = stream.read(33)
        if len(data) != 32:
            raise ValueError("invalid attestation key")
        return data


def place(catalogue, pack, interface, gate_key):
    pack = pack.resolve(strict=True)
    if (gate_key != gate_key.resolve(strict=True) or any(gate_key.is_relative_to(root) for root in
            (catalogue.resolve(), pack, HERE.parent))):
        raise ValueError("attestation key must be in a separate private host directory")
    gate_hash = digest(read_key(gate_key, os.getuid()))
    identity = digest((pack / "manifest.json").read_bytes())
    value = manifest(pack, identity)
    for _ in chunks(pack, value):
        pass
    entry = json.loads((HERE / "agent.json").read_text())
    if "tested" in entry["upstream"]:
        raise ValueError("agent.json must not name a tested commit; placement takes it from the pack")
    # Nullius needs the full commit the definition was checked against: the commit this pack was built from.
    entry["upstream"]["tested"] = value["openskydive_commit"]
    target = catalogue.resolve() / "agents" / entry["key"]
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise ValueError("entry already exists; choose a fresh catalogue")
    stage = Path(tempfile.mkdtemp(prefix=".openskydive-", dir=target.parent))
    try:
        for name in HOST_FILES:
            shutil.copyfile(HERE / name, stage / name)
        shutil.copyfile(HERE.parent / "model_routes.py", stage / "model_routes.py")
        release = {"desktop_role": "stock", "pack": str(pack), "sha256": identity, "interface": interface,
                   "gate_key_file": str(gate_key), "gate_key_sha256": gate_hash,
                   "files": {p.name: digest(p.read_bytes()) for p in sorted(stage.iterdir())}}
        (stage / "release.json").write_text(json.dumps(release, sort_keys=True) + "\n")
        (stage / "agent.json").write_text(json.dumps(entry, indent=2) + "\n")
        os.rename(stage, target)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
    return target / "agent.json"

