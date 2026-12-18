"""Rebuild the generic desktop support archive (support1) from pinned Ubuntu Jammy packages.

usage: python3 -I build_support.py DEBS_DIR OUT_TAR

The archive holds only user-space libraries, GObject typelibs and the packages' copyright files.
It installs nothing, starts no service and changes nothing in the image. Every input package is
checked against the SHA-256 pinned below before it is read. The output is byte-for-byte reproducible.
"""
import hashlib
import io
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

LIB = "usr/lib/x86_64-linux-gnu/"
GIR = LIB + "girepository-1.0/"
# package file, SHA-256, then (archive path, path inside the package) for each file taken from it.
PACKAGES = (
    ("libgirepository-1.0-1_1.72.0-1_amd64.deb",
     "2564342ced21cd09786ab7af1bb66c384fc183c05e1dce1b1bbcf0313f1998c6",
     ("libgirepository-1.0.so.1", "libgirepository-1.0.so.1.0.0"), ()),
    ("gir1.2-glib-2.0_1.72.0-1_amd64.deb",
     "7d4f3aa077ff0358ab34cea1298f2b99990ebc6a4ed81fadd73bd4a846f6976c",
     (), ("GIRepository-2.0", "GLib-2.0", "GModule-2.0", "GObject-2.0", "Gio-2.0")),
    ("gir1.2-freedesktop_1.72.0-1_amd64.deb",
     "c42af0e321a6fbd9fd313294d2c4a419be981c8295e065b6960e15a2655724f7",
     (), ("DBus-1.0",)),
    ("gir1.2-atspi-2.0_2.44.0-3_amd64.deb",
     "c471afd53d03216643cb5fb7d3e0587b27a6bda84d44bc67f566beadbd693781",
     (), ("Atspi-2.0",)),
    ("libatspi2.0-0_2.44.0-3_amd64.deb",
     "93b243e9d8fb3de9ba78251cf3dec2c6b66836ea7329ae4026981ce8dda62de4",
     ("libatspi.so.0", "libatspi.so.0.0.1"), ()),
    ("libxi6_2%3a1.8-1ubuntu0.2_amd64.deb",
     "201fc6c6d8fa44d024ba5114731baa76f10753e97f0414012364db8b337a59fb",
     ("libXi.so.6", "libXi.so.6.1.0"), ()),
    ("libxtst6_2%3a1.2.3-1ubuntu0.22.04.1_amd64.deb",
     "1cda20d06d364fbe534755cfbe60e387fcecac537e7ab5b8c7a9e83bffd911f8",
     ("libXtst.so.6", "libXtst.so.6.1.0"), ()),
    ("libxkbcommon0_1.4.0-1_amd64.deb",
     "a0470edb237d52b71ad41f755c043164abed01423585ed5ea19525b3baaf84f7",
     ("libxkbcommon.so.0", "libxkbcommon.so.0.0.0"), ()),
)


def package_name(filename: str) -> str:
    return filename.split("_", 1)[0]


def members(deb: Path, digest: str) -> dict:
    data = deb.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise SystemExit(f"{deb.name}: SHA-256 differs from the pinned package")
    with tempfile.TemporaryDirectory() as scratch:
        # dpkg-deb reads this verified copy, never the input file a second time.
        copy = Path(scratch, "package.deb")
        copy.write_bytes(data)
        fs = subprocess.run(["dpkg-deb", "--fsys-tarfile", str(copy)], check=True,
                            capture_output=True, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}).stdout
    tar = tarfile.open(fileobj=io.BytesIO(fs))
    return {m.name.removeprefix("./"): (m, tar) for m in tar.getmembers()}


def entries(debs: Path) -> list:
    lib, typelib, licenses = {}, {}, {}
    for filename, digest, libs, typelibs in PACKAGES:
        found = members(debs / filename, digest)
        for name in libs:
            member, tar = found[LIB + name]
            if member.issym():
                if "/" in member.linkname:
                    raise SystemExit(f"{filename}: unexpected link {name}")
                lib[name] = ("link", member.linkname)
            elif member.isfile():
                lib[name] = ("file", tar.extractfile(member).read())
            else:
                raise SystemExit(f"{filename}: {name} is not a file or link")
        for name in typelibs:
            member, tar = found[GIR + name + ".typelib"]
            if not member.isfile():
                raise SystemExit(f"{filename}: {name}.typelib is not a regular file")
            typelib[name + ".typelib"] = ("file", tar.extractfile(member).read())
        member, tar = found["usr/share/doc/" + package_name(filename) + "/copyright"]
        if not member.isfile():
            raise SystemExit(f"{filename}: copyright is not a regular file")
        licenses[package_name(filename)] = ("file", tar.extractfile(member).read())
    manifest = "".join(f"{digest}  {filename}\n" for filename, digest, _, _ in PACKAGES)
    licenses["SOURCE_SHA256"] = ("file", manifest.encode("ascii"))
    return [("lib", lib), ("typelib", typelib), ("LICENSES", licenses)]


def write(groups: list, out: Path) -> str:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for directory, files in groups:
            info = tarfile.TarInfo(directory)
            info.type, info.mode = tarfile.DIRTYPE, 0o755
            tar.addfile(info)
            for name in sorted(files):
                kind, value = files[name]
                info = tarfile.TarInfo(f"{directory}/{name}")
                if kind == "link":
                    info.type, info.mode, info.linkname = tarfile.SYMTYPE, 0o777, value
                    tar.addfile(info)
                else:
                    info.mode, info.size = 0o644, len(value)
                    tar.addfile(info, io.BytesIO(value))
    data = buffer.getvalue()
    with open(out, "xb") as handle:
        handle.write(data)
    return hashlib.sha256(data).hexdigest()


def main(argv: list) -> int:
    if len(argv) != 2:
        raise SystemExit(__doc__)
    print(write(entries(Path(argv[0])), Path(argv[1])))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
