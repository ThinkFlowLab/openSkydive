"""Remove build-time interpreter paths from Python console entry points."""
import base64
import csv
import hashlib
import shutil
import sys
import sysconfig
from pathlib import Path


def materialize_terminfo(root):
    """Replace terminfo aliases with ".." targets by copies: Jammy's backported
    tarfile data filter resolves link targets from the extraction root."""
    terminfo = root.resolve() / "share/terminfo"
    plan = []  # Validate every alias before changing any; rglob never enters directory links.
    for alias in terminfo.rglob("*"):
        if not alias.is_symlink() or ".." not in alias.readlink().parts:
            continue
        try:
            target = alias.resolve(strict=True)
        except (OSError, RuntimeError) as error:  # dangling or looping
            raise ValueError(f"unresolvable terminfo alias: {alias}") from error
        # Lexical prefix: share/ or terminfo/ reached through a link also fails closed.
        if not target.is_file() or not target.is_relative_to(terminfo):
            raise ValueError(f"invalid terminfo alias: {alias}")
        plan.append((alias, target))
    for alias, target in plan:
        partial = alias.with_name(f".{alias.name}.materialized")
        with partial.open("xb") as stream:  # exclusive create: never reuses an existing path
            stream.write(target.read_bytes())
        shutil.copymode(target, partial)
        partial.replace(alias)  # rename(2) replaces the link entry itself, never its target
    return len(plan)


def main():
    root = Path(sys.argv[1]).resolve()
    materialize_terminfo(root)
    site = Path(sysconfig.get_path("purelib"))
    old = b"#!" + str(root / "bin").encode() + b"/python"
    changed = {}
    for path in (root / "bin").iterdir():
        if not path.is_file() or path.is_symlink():
            continue
        with path.open("rb") as stream:
            first = stream.readline(4096)
            if not first.startswith(old):
                continue
            body = stream.read()
        # A shell trampoline remains valid Python source for console scripts.
        script = b"#!/bin/sh\n'''exec' \"$(dirname \"$0\")/python3\" \"$0\" \"$@\"\n' '''\n" + body
        path.write_bytes(script)
        digest = base64.urlsafe_b64encode(hashlib.sha256(script).digest()).rstrip(b"=").decode()
        changed[path] = ("sha256=" + digest, str(len(script)))

    for record in sorted(site.glob("*.dist-info/RECORD")):
        with record.open(newline="") as stream:
            rows = list(csv.reader(stream))
        dirty = False
        for row in rows:
            path = (site / row[0]).resolve()
            if path in changed:
                row[1:] = changed[path]
                dirty = True
        if dirty:
            with record.open("w", newline="") as stream:
                csv.writer(stream, lineterminator="\n").writerows(rows)


if __name__ == "__main__":
    main()
