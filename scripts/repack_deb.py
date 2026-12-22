"""Rewrites the .deb Tauri built: the runtime's links are links again, and the data is xz instead of gzip.

Tauri copies what a link in a resource folder points to, so bin/python3.12 would ship three times.
Usage: repack_deb.py <package.deb> <runtime folder the package was built from>
"""

import filecmp
import hashlib
import subprocess
import sys
import tempfile
from pathlib import Path

PACKAGED_RUNTIME = "usr/lib/*/bridge/runtime"


def restore_links(runtime: Path, packaged: Path) -> None:
    for link in sorted(path for path in runtime.rglob("*") if path.is_symlink()):
        copy = packaged / link.relative_to(runtime)
        # A link to a folder, or a copy of something else, is not what this script undoes.
        if not (copy.is_file() and link.is_file() and filecmp.cmp(copy, link, shallow=False)):
            raise SystemExit(f"{copy} is not a copy of what {link} points to")
        copy.unlink()
        copy.symlink_to(link.readlink())


def describe_content(root: Path) -> None:
    """Writes md5sums and Installed-Size (KiB) for the files the package now has."""
    files = sorted(
        path for path in root.rglob("*")
        if path.is_file() and not path.is_symlink() and path.relative_to(root).parts[0] != "DEBIAN"
    )
    sums = [f"{hashlib.md5(path.read_bytes()).hexdigest()}  {path.relative_to(root).as_posix()}\n" for path in files]
    (root / "DEBIAN/md5sums").write_text("".join(sums), encoding="utf-8")
    control = root / "DEBIAN/control"
    lines = [line for line in control.read_text(encoding="utf-8").splitlines() if not line.startswith("Installed-Size:")]
    kib = -(-sum(path.stat().st_size for path in files) // 1024)
    control.write_text("\n".join([lines[0], f"Installed-Size: {kib}", *lines[1:]]) + "\n", encoding="utf-8")


def repack(deb: Path, runtime: Path) -> None:
    with tempfile.TemporaryDirectory(dir=deb.parent) as folder:
        root = Path(folder) / "package"
        subprocess.run(["dpkg-deb", "-R", str(deb), str(root)], check=True)
        (packaged,) = root.glob(PACKAGED_RUNTIME)
        restore_links(runtime, packaged)
        describe_content(root)
        smaller = Path(folder) / deb.name
        subprocess.run(["dpkg-deb", "-Zxz", "--root-owner-group", "-b", str(root), str(smaller)], check=True)
        smaller.replace(deb)


if __name__ == "__main__":
    repack(Path(sys.argv[1]), Path(sys.argv[2]))
