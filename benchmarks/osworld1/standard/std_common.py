"""Checks shared by the standard participant's processes. Standard library only, Python 3.10+.

``Missing`` names a contract the participant needs and does not have: nothing runs past it.
"""

from __future__ import annotations

import hashlib
import io
import ipaddress
import json
import os
import re
import shutil
import socket
import sys
import tarfile
import tempfile
import types
from pathlib import Path
from urllib.parse import urlsplit

#: The pack's runtime relative to its unpacked root, on the participant and in the desktop alike.
RUNTIME_DIR = "runtime"
RUNTIME_PYTHON = RUNTIME_DIR + "/bin/python3"
#: Each pinned group holds exactly these files.
PINNED = {"glue": ("port_client.py", "desktop_code.py", "keeper.py"), "host": ("pack.py",)}
#: The host's own desktop input and display: never opened by a participant process.
HOST_DESKTOP = ("/dev/input", "/dev/uinput", "/tmp/.X11-unix", "/tmp/.ICE-unix")
_HEX = re.compile(r"[0-9a-f]{64}")


class Missing(Exception):
    """A contract the participant needs is absent or does not match."""


def relay_target(url: str) -> tuple:
    """Accept the two fixed transports used by the local fixture and the isolated Nullius participant."""
    try:
        parts = urlsplit(url)
        host, port = parts.hostname, parts.port
    except ValueError:
        raise Missing("invalid native relay address") from None
    local = host == "127.0.0.1" and bool(re.fullmatch(r"/[A-Za-z0-9_-]{1,64}/v1", parts.path))
    # Nullius's relay route tag (pinned runner/run.py:1521-1523, ``tag_of``): ``u`` and the unit's four-digit index,
    # then ``r`` and the attempt (1, 2, ... without leading zeros) only when the run has more than one attempt.
    internal = host == "relay" and port == 8080 and bool(re.fullmatch(r"/u[0-9]{4}(?:r[1-9][0-9]*)?/v1", parts.path))
    if (parts.scheme != "http" or not port or parts.username is not None or parts.password is not None
            or parts.query or parts.fragment or not (local or internal)):
        raise Missing("invalid native relay address")
    return host, port


def only_connect(target: tuple | None = None) -> None:
    """Restrict the model or stand-in process to the participant's allowed socket destinations."""
    peers = {target} if target else set()
    if target and target[0] == "relay":
        answers = socket.getaddrinfo(*target, family=socket.AF_INET, type=socket.SOCK_STREAM)
        peers = {row[4][:2] for row in answers}
        private_ranges = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
        if not peers or any(port != 8080 or not any(ipaddress.IPv4Address(host) in network for network in private_ranges)
                            for host, port in peers):
            raise Missing("internal relay did not resolve to a private IPv4 address")

    def check(event: str, args: tuple) -> None:
        if event == "socket.connect":
            sock, address = args[0], args[1]
            if (target is None or sock.family != socket.AF_INET or not isinstance(address, tuple)
                    or tuple(address[:2]) not in peers):
                raise PermissionError("only the supplied model endpoint may be reached")
        elif event == "socket.getaddrinfo":
            host = args[0].decode("ascii", "replace") if isinstance(args[0], bytes) else args[0]
            if target is None or host not in ({target[0]} | {p[0] for p in peers}):
                raise PermissionError("only the supplied model endpoint may be resolved")
        elif event == "socket.sendto":
            raise PermissionError("no datagrams")
        elif event == "open" and isinstance(args[0], str) and args[0].startswith(HOST_DESKTOP):
            raise PermissionError("the host's desktop is not the agent's")

    sys.addaudithook(check)


def read_pins(path: str) -> dict:
    """The pinned placement: {"glue"|"host": {"dir", "sha256": {file: hex}}, "pack": {"dir", "manifest_sha256"}}."""
    try:
        with open(path, "rb") as f:
            value = json.loads(f.read(65537))
    except (OSError, ValueError) as error:
        raise Missing(f"the pins file {path!r} is not readable JSON: {error}") from None

    def placed(entry: object) -> bool:
        return isinstance(entry, dict) and isinstance(entry.get("dir"), str) and os.path.isabs(entry["dir"])

    if not isinstance(value, dict):
        raise Missing("the pins file is not a JSON object")
    for name in ("glue", "host", "pack"):
        entry = value.get(name)
        if isinstance(entry, dict) and entry.get("dir") == {"glue": "common", "host": "stock", "pack": "pack"}[name]:
            entry["dir"] = str(Path(path).resolve().parent / entry["dir"])
    for group, names in PINNED.items():
        entry = value.get(group)
        digests = entry.get("sha256") if isinstance(entry, dict) else None
        if not (placed(entry) and isinstance(digests, dict) and sorted(digests) == sorted(names)
                and all(isinstance(d, str) and _HEX.fullmatch(d) for d in digests.values())):
            raise Missing(f"pins: {group!r} needs an absolute 'dir' and the sha256 of exactly {', '.join(names)}")
    pack = value.get("pack")
    if not (placed(pack) and isinstance(pack.get("manifest_sha256"), str) and _HEX.fullmatch(pack["manifest_sha256"])):
        raise Missing("pins: 'pack' needs an absolute 'dir' and its 'manifest_sha256'")
    return value


def pinned_bytes(pins: dict, group: str, name: str) -> bytes:
    path = os.path.join(pins[group]["dir"], name)
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as error:
        raise Missing(f"the pinned {group} file {path} is not readable: {error}") from None
    if hashlib.sha256(data).hexdigest() != pins[group]["sha256"][name]:
        raise Missing(f"{path} is not the pinned {group} {name}")
    return data


def load_pinned(pins: dict, group: str, stems: tuple) -> dict:
    """The pinned modules, in the order given, each run from the very bytes whose digest was checked."""
    modules = {}
    for stem in stems:
        digest = pins[group]["sha256"][stem + ".py"]
        present = sys.modules.get(stem)
        if present is not None:
            if getattr(present, "__pinned__", None) != digest:
                raise Missing(f"a module named {stem!r} is already loaded and is not the pinned one")
            modules[stem] = present
            continue
        path = os.path.join(pins[group]["dir"], stem + ".py")
        source = pinned_bytes(pins, group, stem + ".py")
        module = types.ModuleType(stem)
        module.__file__, module.__pinned__ = path, digest
        sys.modules[stem], saved = module, list(sys.path)
        try:
            exec(compile(source, path, "exec"), module.__dict__)
        except BaseException:
            del sys.modules[stem]
            raise
        finally:
            sys.path[:] = saved  # nothing else is imported from the pinned folder
        modules[stem] = module
    return modules


def pack_archive(pins: dict) -> tuple:
    """The pack's archive (bytes, file name, sha256), its manifest, chunks and whole checked by host/pack.py."""
    pack = load_pinned(pins, "host", ("pack",))["pack"]
    where = pins["pack"]["dir"]
    try:
        value = pack.manifest(where, pins["pack"]["manifest_sha256"])
        data = b"".join(part for _, part in pack.chunks(where, value))
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise Missing(f"the pack at {where} is not the pinned one: {type(error).__name__}: {error}") from None
    return data, value["archive"]["file"], value["archive"]["sha256"]


def unpack_runtime(data: bytes, digest: str, cache: Path) -> Path:
    """The pack unpacked once here under ``cache/<digest>``, as this user, through tarfile's 'data' filter (no
    absolute or escaping paths or links, no devices, no set-id bits); its Python."""
    if not _HEX.fullmatch(digest) or hashlib.sha256(data).hexdigest() != digest:
        raise Missing("the archive is not the one its manifest names")
    final = Path(cache) / digest
    if not final.is_dir():
        if not hasattr(tarfile, "data_filter"):
            raise Missing("tarfile's 'data' extraction filter (Python 3.10.12 or later) on the participant")
        Path(cache).mkdir(parents=True, exist_ok=True, mode=0o700)
        staging = tempfile.mkdtemp(prefix=".part-", dir=cache)
        try:
            with tarfile.open(fileobj=io.BytesIO(data)) as tar:
                tar.extractall(staging, filter="data")
            os.rename(staging, final)
        except (tarfile.TarError, OSError) as error:
            if not final.is_dir():
                raise Missing(f"the pack does not unpack in user space: {type(error).__name__}: {error}") from None
        finally:
            shutil.rmtree(staging, ignore_errors=True)
    python = final / RUNTIME_PYTHON
    if not python.is_file():
        raise Missing(f"the pack holds no {RUNTIME_PYTHON}")
    return python
