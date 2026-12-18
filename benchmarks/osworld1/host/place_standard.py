"""Create a fresh, proof-free computer-port catalogue for offline qualification."""
import argparse
import copy
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tarfile
import tempfile

# Run as documented with `python3 -I`, which leaves the script's own folder off sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from pack import chunks, digest, manifest  # noqa: E402
from place import HERE, TRANSPORT, place  # noqa: E402

sys.path.insert(0, str(HERE.parent))
import model_routes  # noqa: E402


SUPPORT_TOPS, SUPPORT_NEEDED = {"lib", "typelib", "libexec", "share", "LICENSES"}, {"lib", "typelib", "LICENSES"}
SUPPORT_FILE, SUPPORT_LIMIT = "support.tar", 256 << 20
GLIBC = re.compile(r"(?:ld-linux[\w-]*|libc|libm|libdl|libpthread|librt)\.so\b")
# The placed files a version's content tag covers: everything copied from this checkout. Left out: the host-specific
# stock/release.json (pack path, interface, attestation key digest) and agent.json, and pins.json, which only
# restates digests the tag already covers (glue, stock/pack.py, the pack manifest and the support archive).
CONTENT_DIRS, CONTENT_TOP, NOT_CONTENT = {"standard", "common", "stock"}, {"dispatch.py", "model_routes.py"}, {
    "stock/release.json", "stock/agent.json", "pins.json"}
CONTENT_SCHEME = 2
# What a run of the placed entry gets, the same for every version name: its options and their env.
OPTIONS = {
    # One value: the original stock OSWorld transport was removed. The option stays so that existing run commands
    # (--option transport=standard) still resolve.
    "transport": {"summary": "Use the standard per-action computer port.",
                  "values": ["standard"], "default": "standard"},
    "profile": {"summary": "Select the openSkydive benchmark guidance for this session.",
                "values": ["raw", "assisted-v1", "assisted-v2"], "default": "raw"},
    # The shipping agent the bridge runs, as the product names them (OPENSKYDIVE_AGENT): the jiuwen agent, the
    # product's default, or the classic agent. One version serves both.
    "agent": {"summary": "Select openSkydive's agent: jiuwen (the product's default) or classic.",
              "values": ["jiuwen", "classic"], "default": "jiuwen"},
    # The model route is a run option: one version, and so one proof, serves every route. The run's
    # --model must be the selected route's model (model_routes.check_identity, in dispatch.py).
    "route": {"summary": "Select the model route from model_routes.py; --model must be that route's model.",
              "values": list(model_routes.ROUTES), "default": model_routes.DEFAULT_ROUTE}}
OPTION_ENV = {"OSD_TRANSPORT": "{opt_transport}", "OSD_PROFILE": "{opt_profile}", "OSD_AGENT": "{opt_agent}",
              "OSD_ROUTE": "{opt_route}"}


def content_files(files):
    """The checkout-derived part of the placed file map, {relative path: sha256}; ValueError for an unknown file."""
    out = {}
    for path, sha in files.items():
        parts = PurePosixPath(path).parts
        if path in NOT_CONTENT or path == "support/" + SUPPORT_FILE:
            continue  # host-specific, or covered by the support digest
        if not (path in CONTENT_TOP or (len(parts) == 2 and parts[0] in CONTENT_DIRS)):
            raise ValueError(f"placement made an unexpected file: {path[:120]!r}")
        out[path] = sha
    return out


def definition_content(entry):
    """The placed agent entry without what names or pins its own version: ``default``, the version key's name and the
    start argv's last word (the participant.json digest, host-specific). Everything else a run gets stays: schema, key,
    label, summary, upstream, options, the top-level env and the version's model, install, env and start."""
    (block,) = entry["versions"].values()
    block = copy.deepcopy(block)
    block["start"]["acp"] = block["start"]["acp"][:-1]
    return {**{k: copy.deepcopy(v) for k, v in entry.items() if k not in ("default", "versions")}, "version": block}


def content_version(pack_manifest_sha256, support_sha256, files, definition):
    """The version name: messages-v1[-support1]-c<12 hex>, the start of the sha256 of a canonical JSON of the pack
    manifest digest, the support digest (or null), the checkout-derived placed files and the placed agent entry's
    version-independent content (``definition_content``). The route, the interface and the attestation key are not in
    it, so one version serves every route on any host. It names what is placed, not how it was placed."""
    content = {"scheme": CONTENT_SCHEME, "pack_manifest_sha256": pack_manifest_sha256,
               "support_sha256": support_sha256, "files": content_files(files), "definition": definition}
    tag = digest(json.dumps(content, sort_keys=True, separators=(",", ":")).encode())[:12]
    return ("messages-v1" if support_sha256 is None else "messages-v1-support1") + "-c" + tag


def checked_support(path, sha256):
    """The operator-verified support archive: exact digest, fixed layout, tarfile 'data' safety; else ValueError."""
    if not re.fullmatch(r"[0-9a-f]{64}", sha256 or "") or not hasattr(tarfile, "data_filter"):
        raise ValueError("--standard-support-sha256 needs 64 lowercase hex digits (and Python 3.10.12+)")
    path = path.resolve(strict=True)
    if not path.is_file() or path.stat().st_size > SUPPORT_LIMIT:
        raise ValueError("the support archive is not a bounded regular file")
    data, tops = path.read_bytes(), set()
    if digest(data) != sha256:
        raise ValueError("the support archive does not match --standard-support-sha256")
    try:
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tar:
            for m in tar:
                parts = PurePosixPath(m.name).parts
                if not parts and m.isdir():
                    continue  # "./"
                if (not parts or parts[0] not in SUPPORT_TOPS or ".." in parts or m.mode & 0o7000
                        or not (m.isfile() or m.isdir() or m.issym()) or (parts[0] == "lib" and GLIBC.match(parts[-1]))):
                    raise ValueError(f"support member not allowed: {m.name[:120]!r}")
                tarfile.data_filter(m, "/nonexistent-support-root")  # absolute, escaping, outside links
                tops.add(parts[0])
    except tarfile.TarError as error:
        raise ValueError(f"support archive rejected: {type(error).__name__}") from None
    if not SUPPORT_NEEDED <= tops:
        raise ValueError("the support archive needs lib/, typelib/ and LICENSES/")
    return data


def standard_place(catalogue, pack, interface, gate_key, support=None, support_sha256=None, app_commit=None):
    """Place a fresh participant; with ``app_commit``, refuse a pack built from any other openSkydive commit."""
    if app_commit is not None and not re.fullmatch(r"[0-9a-f]{40}", app_commit):
        raise ValueError("--app-commit needs a full 40-digit lowercase commit")
    support_data = checked_support(support, support_sha256) if support else None
    if gate_key.resolve(strict=True).is_relative_to(catalogue.resolve()):
        raise ValueError("the stock attestation key must be outside the participant catalogue")
    pack = pack.resolve(strict=True)
    identity = digest((pack / "manifest.json").read_bytes())
    table = manifest(pack, identity)
    if app_commit is not None and table["openskydive_commit"] != app_commit:
        raise ValueError("the pack was built from another openSkydive commit than --app-commit")
    target = catalogue.resolve() / "agents/openskydive-osworld1"
    if target.exists():
        raise ValueError("choose a fresh, separate qualification catalogue")
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".osd-standard-", dir=target.parent) as temp:
        work = Path(temp)
        nested = place(work / "stock-catalogue", pack, interface, gate_key)
        stock_entry = json.loads(nested.read_text())
        model = stock_entry["versions"]["raw-v1"]["model"]
        stock = work / "participant/stock"
        stock.parent.mkdir(mode=0o700)
        nested.unlink()
        nested.parent.rename(stock)
        root = stock.parent
        stock_release = digest((stock / "release.json").read_bytes())
        sources = root / "standard"
        sources.mkdir()
        for source in sorted((HERE.parent / "standard").glob("*.py")):
            shutil.copyfile(source, sources / source.name)
        for name in ("port_client.py", "desktop_code.py"):  # acp_agent.load_runtime resolves these from standard/
            shutil.copyfile(TRANSPORT / name, sources / name)
        shutil.copyfile(HERE.parent / "model_routes.py", sources / "model_routes.py")
        shutil.copyfile(HERE.parent / "model_routes.py", root / "model_routes.py")  # dispatch.py checks the route
        if not (sources / "acp_agent.py").is_file():
            raise ValueError("standard participant source is incomplete")
        glue = root / "common"
        glue.mkdir()
        for name in ("keeper.py", "port_client.py", "desktop_code.py"):  # this checkout's own transport
            shutil.copyfile(TRANSPORT / name, glue / name)
        shutil.copyfile(HERE / "dispatch.py", root / "dispatch.py")
        if support_data is not None:  # a regular file in the same read-only participant tree; never in stock/
            (root / "support").mkdir()
            (root / "support" / SUPPORT_FILE).write_bytes(support_data)
        files = {str(f.relative_to(root)): digest(f.read_bytes()) for f in sorted(root.rglob("*")) if f.is_file()}
        # These are regular files in the portable participant's read-only mount.
        # The generic desktop receives only the runtime archive and the public keeper.
        portable_pack = root / "pack"
        portable_pack.mkdir()
        (portable_pack / "manifest.json").write_bytes((pack / "manifest.json").read_bytes())
        for name, data in chunks(pack, table):
            (portable_pack / name).write_bytes(data)
        pins = {"glue": {"dir": "common", "sha256": {p.name: files["common/" + p.name] for p in glue.iterdir()}},
                "host": {"dir": "stock", "sha256": {"pack.py": files["stock/pack.py"]}},
                "pack": {"dir": "pack", "manifest_sha256": identity}}
        if support_data is not None:
            pins["support"] = {"dir": "support", "sha256": support_sha256}
        pins_path = root / "pins.json"
        pins_path.write_text(json.dumps(pins, sort_keys=True) + "\n")
        files["pins.json"] = digest(pins_path.read_bytes())
        index = {"schema": 1, "pack_sha256": identity,
                 "app": table["openskydive_commit"], "archive_sha256": table["archive"]["sha256"],
                 "stock_release_sha256": stock_release, "routes": list(model_routes.ROUTES), "files": files}
        if support_data is not None:
            index["support_sha256"] = support_sha256
        index_path = root / "participant.json"
        index_path.write_text(json.dumps(index, sort_keys=True) + "\n")
        block = {"model": model, "install": {"python": "3.10"},
                 # A version's env replaces the top-level env as a whole (Nullius definitions.resolve), so it
                 # repeats all three option variables.
                 "env": dict(OPTION_ENV),
                 "start": {"acp": ["/usr/bin/python3", "-I", "{here}/dispatch.py", digest(index_path.read_bytes())]}}
        shared = {"schema": "nullius.agent/v1", "key": target.name, "label": "openSkydive",
                  "summary": "Shipping openSkydive on a supplied computer port.",
                  "upstream": stock_entry["upstream"], "options": copy.deepcopy(OPTIONS), "env": dict(OPTION_ENV)}
        version = content_version(identity, support_sha256 if support_data is not None else None, files,
                                  definition_content({**shared, "versions": {"": block}}))
        entry = {**shared, "default": version, "versions": {version: block}}
        (root / "agent.json").write_text(json.dumps(entry, indent=2) + "\n")
        root.rename(target)
    return target / "agent.json"


if __name__ == "__main__":
    os.umask(0o077)
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--catalogue", type=Path, required=True)
    args.add_argument("--pack", type=Path, required=True)
    args.add_argument("--gate-key-file", type=Path, required=True)
    args.add_argument("--interface", required=True)
    args.add_argument("--standard-support", type=Path)
    args.add_argument("--standard-support-sha256")
    args.add_argument("--app-commit", help="refuse a pack whose manifest names another openskydive_commit")
    opt = args.parse_args()
    if (opt.standard_support is None) != (opt.standard_support_sha256 is None):
        args.error("--standard-support and --standard-support-sha256 go together")
    print(standard_place(opt.catalogue, opt.pack, opt.interface, opt.gate_key_file,
                         opt.standard_support, opt.standard_support_sha256, opt.app_commit))
