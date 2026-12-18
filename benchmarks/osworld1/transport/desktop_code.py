"""Desktop-side step programs for the osworld1 transport (original, locally owned glue).

Specifications consulted, as specifications only: MCP CallToolResult and the openSkydive wire
brief (uint32 BE size + compact UTF-8 JSON <= 8 MiB, carried as <= 8 fixed slots of <= 1 MiB
plus a sized SHA-256 manifest). Generated programs are constant text; every parameter is
literal-bound through one JSON string literal. Assumed harness contract: the step result field
"files" is a list of {"path", "base64"} objects (or a path -> base64 map) for requested paths.
"""
from __future__ import annotations

import base64
import hashlib
import json
import posixpath

SLOTS = 8
MAX_FILE = 1024 * 1024
MAX_LINE = 1024 * 1024
TOOLS = ("computer_use", "computer_use_reset")
_HEX = set("0123456789abcdef")


class ReplyError(ValueError):
    """Fail-closed transport error; the message is a fixed code, never payload text."""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _abs(path: object) -> str:
    if (not isinstance(path, str) or not path.startswith("/") or len(path) > 256
            or any(c in path for c in "\x00\r\n") or posixpath.normpath(path) != path):
        raise ReplyError("bad_path")
    return path


def _rel(path: object) -> bool:
    return (isinstance(path, str) and 0 < len(path) <= 240 and not any(c in path for c in "\x00\r\n\\")
            and all(p not in ("", ".", "..") for p in path.split("/")))


def _seconds(value: object, cap: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= cap:
        raise ReplyError("bad_seconds")
    return float(value)


def _env(env: object) -> dict:
    if not isinstance(env, dict) or len(env) > 256 or not all(
            isinstance(k, str) and isinstance(v, str) and k and "=" not in k and "\x00" not in k + v
            for k, v in env.items()):
        raise ReplyError("bad_env")
    return env


def _bind(params: dict, body: str) -> str:
    literal = repr(json.dumps(params, sort_keys=True, separators=(",", ":"), allow_nan=False))
    return "import json\nP = json.loads(" + literal + ")\n" + body


_RESULT = r'''import os

def done(ok):
    fd = os.open(P["result"], os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write('{"ok":true}' if ok else '{"ok":false}')
'''

_CALL = r'''import hashlib, os, socket, struct, time
FAIL = b'{"content":[{"type":"text","text":"transport failure"}],"isError":true}'

def fetch():
    deadline = time.monotonic() + P["wait"]
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    def recv(n):
        left = deadline - time.monotonic()
        if left <= 0:
            raise OSError("deadline")
        s.settimeout(left)
        data = s.recv(n)
        if not data:
            raise OSError("eof")
        return data
    try:
        s.settimeout(P["wait"])
        s.connect(P["sock"])
        s.sendall(P["line"].encode("utf-8"))
        head = b""
        while len(head) < 4:
            head += recv(4 - len(head))
        size = struct.unpack(">I", head)[0]
        if size > P["max"]:
            return FAIL, False
        body = bytearray()
        while len(body) < size:
            body += recv(min(65536, size - len(body)))
        return bytes(body), True
    except OSError:
        return FAIL, False
    finally:
        s.close()

def put(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)

body, ok = fetch()
M = P["chunk"]
chunks = [body[i * M:(i + 1) * M] for i in range(len(P["files"]) - 1)]
for path, chunk in zip(P["files"][1:], chunks):
    put(path, chunk)
sha = lambda b: hashlib.sha256(b).hexdigest()
put(P["files"][0], json.dumps({"seq": P["seq"], "ok": ok, "size": len(body), "sha256": sha(body),
    "files": [{"size": len(c), "sha256": sha(c)} for c in chunks]}, separators=(",", ":")).encode())
'''

_UNPACK = r'''import hashlib, shutil, signal, tarfile
CREATED = []

def run():
    # The archive is pinned by digest and was proven at pack time to extract under tarfile's strict data filter
    # (no absolute or escaping paths or links, no devices, no set-id bits); extract it exactly that way here.
    if os.geteuid() == 0 or not hasattr(tarfile, "data_filter"):
        return False
    if any(os.environ.get(k) != v for k, v in P["env"].items()):
        return False
    digest, size = hashlib.sha256(), 0
    with os.fdopen(os.open(P["archive"], os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            size += len(chunk)
            if size > P["limit"]:
                return False
            digest.update(chunk)
        if digest.hexdigest() != P["archive_sha256"]:
            return False
        f.seek(0)  # extract the very bytes just hashed, never the path again
        with tarfile.open(fileobj=f, mode="r:*") as tar:
            members = tar.getmembers()
            if len(members) > 50000 or sum(m.size for m in members if m.isreg()) > P["limit"]:
                return False
            os.mkdir(P["root"], 0o700)
            CREATED.append(True)
            tar.extractall(P["root"], members=members, filter="data")
    for rel in P["empty"]:
        os.makedirs(os.path.join(P["root"], rel), 0o700)
    return True

def expire(*_):
    raise TimeoutError("deadline")

signal.signal(signal.SIGALRM, expire)
signal.setitimer(signal.ITIMER_REAL, P["seconds"])
try:
    OK = run() is True
except Exception:
    OK = False
finally:
    signal.setitimer(signal.ITIMER_REAL, 0)
if not OK and CREATED:
    shutil.rmtree(P["root"], ignore_errors=True)
done(OK)
'''

_START = r'''import stat, subprocess, time

def child_env():
    # The desktop's own environment (its display and session bus, defaulted when absent), the bundle's bin
    # (the folder of argv[0]) first on PATH, then the given variables.
    env = dict(os.environ)
    env.setdefault("DISPLAY", ":0")
    bus = "/run/user/%d/bus" % os.getuid()
    if "DBUS_SESSION_BUS_ADDRESS" not in env and os.path.exists(bus):
        env["DBUS_SESSION_BUS_ADDRESS"] = "unix:path=" + bus
    env["PATH"] = os.path.dirname(P["argv"][0]) + os.pathsep + env.get("PATH", os.defpath)
    env.update(P["env"])
    return env

def run():
    ready = os.path.join(P["folder"], "driver-ready.json")
    sock = os.path.join(P["folder"], "driver.sock")
    if os.geteuid() == 0 or os.path.lexists(ready) or os.path.lexists(sock):
        return False
    log = os.open(os.path.join(P["folder"], "keeper.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    try:
        proc = subprocess.Popen(P["argv"], cwd=P["cwd"], env=child_env(), stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=log, close_fds=True, start_new_session=True)
    finally:
        os.close(log)
    deadline = time.monotonic() + P["seconds"]
    while time.monotonic() < deadline and proc.poll() is None:
        try:
            with os.fdopen(os.open(ready, os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
                data = f.read(64)
        except FileNotFoundError:
            time.sleep(0.05)
            continue
        st = os.lstat(sock) if os.path.lexists(sock) else None
        if (data == b'{"ok":true}' and st is not None and stat.S_ISSOCK(st.st_mode)
                and st.st_uid == os.getuid() and stat.S_IMODE(st.st_mode) == 0o600):
            return True
        break
    if proc.poll() is None:
        os.killpg(proc.pid, 9)
    return False

try:
    OK = run() is True
except Exception:
    OK = False
done(OK)
'''


def reply_files(folder: str, seq: int, slots: int = SLOTS) -> list[str]:
    """Manifest path first, then `slots` fixed data paths; distinct per sequence number."""
    _abs(folder)
    if type(seq) is not int or not 0 <= seq < 2 ** 31:
        raise ReplyError("bad_seq")
    if type(slots) is not int or not 1 <= slots <= SLOTS:
        raise ReplyError("bad_slots")
    base = posixpath.join(folder, f"reply-{seq}")
    return [base + ".manifest.json"] + [f"{base}.{i}.bin" for i in range(slots)]


def call_code(folder: str, seq: int, name: str, arguments: dict, wait: float, slots: int = SLOTS) -> str:
    """Standalone source for exactly one step: one socket call, all requested files written."""
    files = reply_files(folder, seq, slots)
    sock = posixpath.join(folder, "driver.sock")
    if not isinstance(name, str) or name not in TOOLS or not isinstance(arguments, dict) or len(sock) > 107:
        raise ReplyError("bad_call")
    try:
        line = json.dumps({"name": name, "arguments": arguments}, separators=(",", ":"), allow_nan=False) + "\n"
    except (TypeError, ValueError):
        raise ReplyError("bad_arguments") from None
    if len(line) > MAX_LINE:
        raise ReplyError("bad_arguments")
    return _bind({"sock": sock, "line": line, "seq": seq, "files": files, "wait": _seconds(wait, 3600),
                  "max": slots * MAX_FILE, "chunk": MAX_FILE}, _CALL)


def _returned(result: object) -> dict[str, bytes]:
    raw = result.field("files")
    if isinstance(raw, dict):
        items = list(raw.items())
    elif isinstance(raw, list) and all(isinstance(e, dict) for e in raw):
        items = [(e.get("path"), e.get("base64")) for e in raw]
    else:
        raise ReplyError("no_files")
    out: dict[str, bytes] = {}
    for path, data in items:
        if not isinstance(path, str) or not isinstance(data, str) or path in out or len(data) > MAX_FILE * 4 // 3 + 8:
            raise ReplyError("bad_files")
        try:
            out[path] = base64.b64decode(data, validate=True)
        except ValueError:
            raise ReplyError("bad_base64") from None
    return out


def read_reply(result: object, folder: str, seq: int, slots: int = SLOTS) -> dict:
    """Verify manifest, strict slot sizes, SHA-256 and UTF-8; return the genuine CallToolResult."""
    paths = reply_files(folder, seq, slots)
    if getattr(result, "is_error", True) is not False:
        raise ReplyError("step_error")
    files = _returned(result)
    if set(files) != set(paths) or len(files[paths[0]]) > 65536:
        raise ReplyError("file_set")
    try:
        man = json.loads(files[paths[0]].decode("utf-8"))
    except ValueError:
        raise ReplyError("manifest") from None
    if (not isinstance(man, dict) or type(man.get("seq")) is not int or man["seq"] != seq
            or not isinstance(man.get("files"), list) or len(man["files"]) != slots):
        raise ReplyError("manifest")
    if man.get("ok") is not True:
        raise ReplyError("transport")
    total = man.get("size")
    if type(total) is not int or not 0 <= total <= slots * MAX_FILE:
        raise ReplyError("size")
    body = bytearray()
    for i, (entry, path) in enumerate(zip(man["files"], paths[1:])):
        data, want = files[path], min(MAX_FILE, max(0, total - i * MAX_FILE))
        if (not isinstance(entry, dict) or type(entry.get("size")) is not int or entry["size"] != want
                or len(data) != want or entry.get("sha256") != _sha(data)):
            raise ReplyError("slot")
        body += data
    if len(body) != total or man.get("sha256") != _sha(bytes(body)):
        raise ReplyError("digest")
    try:
        reply = json.loads(body.decode("utf-8"))
    except ValueError:
        raise ReplyError("utf8_json") from None
    if not isinstance(reply, dict) or not isinstance(reply.get("content"), list):
        raise ReplyError("shape")
    return reply


def unpack_code(hashes: dict, archive: str, root: str, empty_list: list, env: dict,
                result_path: str, seconds: float) -> str:
    """hashes = {"archive": sha256} of the exact uploaded archive, which is extracted with tarfile's strict data
    filter; empty_list = relative dirs created empty under root; env = desktop entries that must match."""
    if (not isinstance(hashes, dict) or set(hashes) != {"archive"} or not isinstance(hashes["archive"], str)
            or len(hashes["archive"]) != 64 or not set(hashes["archive"]) <= _HEX):
        raise ReplyError("bad_hashes")
    if not isinstance(empty_list, list) or not all(_rel(p) for p in empty_list):
        raise ReplyError("bad_empty")
    return _bind({"archive": _abs(archive), "root": _abs(root), "result": _abs(result_path),
                  "archive_sha256": hashes["archive"], "empty": empty_list,
                  "env": _env(env), "seconds": _seconds(seconds, 3600), "limit": 1 << 30}, _RESULT + _UNPACK)


def start_code(folder: str, cwd: str, argv: list, env: dict, result_path: str, seconds: float) -> str:
    """Launch the resident keeper as the logged-in non-root user; result {"ok": bool} only."""
    _abs(folder)
    if _abs(cwd) != folder and not cwd.startswith(folder + "/"):
        raise ReplyError("bad_cwd")
    if (not isinstance(argv, list) or not 1 <= len(argv) <= 64
            or not all(isinstance(a, str) and a and "\x00" not in a for a in argv)):
        raise ReplyError("bad_argv")
    _abs(argv[0])
    return _bind({"folder": folder, "cwd": cwd, "argv": argv, "env": _env(env), "result": _abs(result_path),
                  "seconds": _seconds(seconds, 600)}, _RESULT + _START)
