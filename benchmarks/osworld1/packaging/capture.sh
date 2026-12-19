#!/usr/bin/env bash
# Run only in a clean, dedicated Jammy amd64 builder. No account files mounted.
set -euo pipefail
export LC_ALL=C DEBIAN_FRONTEND=noninteractive SOURCE_DATE_EPOCH=1704067200
sdk_tar=$(realpath "${1:?SDK archive}")
kit=$(realpath -m "${2:?new kit directory}")
sdk_commit=${3:?computer-use commit}
image=${4:?base image ID}
[[ "$sdk_commit" =~ ^[0-9a-f]{40}$ && "$image" =~ ^sha256:[0-9a-f]{64}$ ]]
. /etc/os-release
[[ "$ID" = ubuntu && "$VERSION_ID" = 22.04 && "$(uname -m)" = x86_64 ]]
[[ ! -e "$kit" || ( -d "$kit" && -z "$(ls -A "$kit")" ) ]] || {
    echo "Capture requires an empty kit directory" >&2; exit 2;
}
mkdir -p "$kit/wheels" "$kit/debs/partial"
cd "$(mktemp -d)"
# libgirepository1.0-dev builds PyGObject against Jammy's AT-SPI. The offline
# pack check installs only runtime libraries, without fetching a package.
runtime_debs=(gir1.2-atspi-2.0 at-spi2-core libcairo2 libx11-6 libxss1 libxkbcommon0)
# Jammy's own CPython 3.10, kept only for assemble.sh's strict extract-check: the guest
# image extracts the runtime with this interpreter's tarfile, so the pack proves it can.
check_debs=(python3)
apt-get update -qq
touch empty.status
apt-get -yq --download-only --no-install-recommends \
    -o Dir::State::status="$PWD/empty.status" -o Dir::Cache::archives="$kit/debs" install \
    "${runtime_debs[@]}" "${check_debs[@]}"
rm -f "$kit/debs/lock"
rmdir "$kit/debs/partial"
apt-get install -yq --no-install-recommends build-essential pkg-config curl ca-certificates git \
    python3-pip libgirepository1.0-dev libcairo2-dev "${runtime_debs[@]}"
python3 -m pip --isolated install uv==0.9.18
uv python install 3.12.12
managed=$(uv python find --managed-python 3.12.12)
python_root=$(dirname "$(dirname "$(realpath "$managed")")")
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner -C "$python_root" -cf - . | gzip -n > "$kit/python.tar.gz"
uv venv --seed --python "$managed" venv
py="$PWD/venv/bin/python"
export COMPUTER_USE_PYTHON="$managed" PIP_DISABLE_PIP_VERSION_CHECK=1
# Upstream's native builder enforces the toolchain named in rust-toolchain.toml.
rustup_url=https://static.rust-lang.org/rustup/archive/1.28.2/x86_64-unknown-linux-gnu/rustup-init
curl -fsSLo rustup-init "$rustup_url"
echo "20a06e644b0d9bd2fbdbfd52d42540bdde820ea7df86e92e533c073da0cdd43c  rustup-init" | sha256sum -c -
chmod +x rustup-init
./rustup-init -y --profile minimal --default-toolchain 1.85.1
export PATH="$HOME/.cargo/bin:$PATH"
src_digest=$(gzip -dc "$sdk_tar" | sha256sum | cut -d' ' -f1)
[[ "$src_digest" = d7916c2dd0805a374f70f72279085bbc91fa508c6b3fa6506b1bca8e4e4fa5f5 ]]
[[ "$(git get-tar-commit-id < <(gzip -dc "$sdk_tar"))" = "$sdk_commit" ]]
printf '%s\n' "$src_digest" > "$kit/sdk_tar_sha256"
mkdir src
tar -xzf "$sdk_tar" -C src
"$py" -m pip install pip==26.3.1 build==1.6.1 setuptools==84.2.1 wheel==0.48.0 \
    pillow==12.3.0 regex==2026.12.10 packaging==26.4 pyproject-hooks==1.3.3
"$py" -m pip freeze --all > "$kit/native-build-python.txt"
(cd src && "$py" -m build --wheel --no-isolation --outdir "$kit/wheels")
sdk_wheels=("$kit"/wheels/openjiuwen_computeruse-*.whl)
[[ ${#sdk_wheels[@]} = 1 && -f "${sdk_wheels[0]}" ]]
# Build GI for our Python, as Jammy's python3-gi is built for 3.10.
"$py" -m pip wheel --no-deps --wheel-dir "$kit/wheels" pycairo==1.26.1
"$py" -m pip wheel --no-deps --find-links "$kit/wheels" --wheel-dir "$kit/wheels" PyGObject==3.48.2
"$py" -m pip wheel --find-links "$kit/wheels" --wheel-dir "$kit/wheels" \
    "${sdk_wheels[0]}[agent]" openjiuwen==0.1.20.post3 anthropic==2.11.0 mcp==1.30.0 \
    'opentelemetry-exporter-otlp-proto-common' PyGObject==3.48.2 pycairo==1.26.1
# Record the exact resolution and isolate the native-wheel build from replay.
printf '%s\n' "$sdk_commit" > "$kit/computer_use_commit"
printf '%s\n' "$image" > "$kit/image_id"
dpkg-query -W -f '${Package} ${Version}\n' | sort > "$kit/builder-packages.txt"
(cd "$kit" && find . -type f ! -name kit.sha256 -print0 | sort -z | xargs -0 sha256sum > kit.sha256)
sha256sum "$kit/kit.sha256"
