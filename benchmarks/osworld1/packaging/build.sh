#!/usr/bin/env bash
# Capture/pack each occupies one Docker container. The operator owns capacity.
set -euo pipefail
umask 077
here=$(cd "$(dirname "$0")" && pwd)
repo=$(git -C "$here" rev-parse --show-toplevel)
mode=${1:-}
commit=${2:-}
[[ "$commit" =~ ^[0-9a-f]{40}$ && "$(git -C "$repo" rev-parse --verify "$commit^{commit}")" = "$commit" ]] || {
    echo "Expected a full, local openSkydive commit" >&2; exit 2;
}
stage_app() {
    local files=(LICENSE scripts/computer-use.ref bridge/openskydive_bridge
        benchmarks/osworld1/guest benchmarks/osworld1/guest_profile.py)
    local profile
    for profile in profile.txt profile-v2.txt; do
        if git -C "$repo" cat-file -e "$commit:benchmarks/osworld1/assisted/$profile" 2>/dev/null; then
            files+=("benchmarks/osworld1/assisted/$profile")
        fi
    done
    git -C "$repo" archive -o "$1" --format=tar "$commit" "${files[@]}"
}
if [[ "$mode" = stage-app && $# = 3 ]]; then
    [[ ! -e "$3" ]]
    stage_app "$3"
    exit
fi
if [[ "$mode" = capture && $# = 5 ]]; then
    sdk=$(realpath "$3")
    output=$(realpath -m "$4")
    image=$(docker image inspect --format '{{.Id}}' "$5")
elif [[ "$mode" = pack && $# = 5 ]]; then
    kit=$(realpath "$3")
    kit_hash=$4
    [[ "$kit_hash" =~ ^[0-9a-f]{64}$ && "$(sha256sum "$kit/kit.sha256" | cut -d' ' -f1)" = "$kit_hash" ]]
    (cd "$kit" && sha256sum --strict -c --quiet kit.sha256)
    output=$(realpath -m "$5")
    image=$(cat "$kit/image_id")
else
    echo "Usage: build.sh capture APP_COMMIT SDK_CLONE NEW_KIT_DIR IMAGE" >&2
    echo "       build.sh pack APP_COMMIT KIT_DIR KIT_SHA256 NEW_PACK_DIR" >&2
    echo "       build.sh stage-app APP_COMMIT NEW_APP_TAR" >&2
    exit 2
fi
[[ "$image" =~ ^sha256:[0-9a-f]{64}$ ]]
mkdir "$output"
scratch=$(mktemp -d --tmpdir="$(dirname "$output")" osd-stage.XXXXXXXX)
trap 'rm -rf -- "$scratch"' EXIT
# The container sees committed scripts, the selected source archive(s) and its own output.
git -C "$repo" archive --format=tar "$commit" benchmarks/osworld1/packaging | tar -xf - -C "$scratch"
scripts=/in/benchmarks/osworld1/packaging
args=(--rm --cpus=4 --memory=6g --pids-limit=512 --security-opt=no-new-privileges
      -v "$scratch:/in:ro" -v "$output:/out")
if [[ "$mode" = capture ]]; then
    sdk_commit=$(git -C "$repo" show "$commit:scripts/computer-use.ref" | sed -n 's/^ref=//p')
    [[ "$sdk_commit" =~ ^[0-9a-f]{40}$ ]]
    git -C "$sdk" archive --format=tar.gz -o "$scratch/sdk.tar.gz" "$sdk_commit"
    action=(bash "$scripts/capture.sh" /in/sdk.tar.gz /out "$sdk_commit" "$image")
else
    stage_app "$scratch/app.tar"
    args+=(--network=none -v "$kit:/kit:ro")
    action=(bash "$scripts/assemble.sh" /kit "$kit_hash" /in/app.tar "$commit" /out)
fi
docker run "${args[@]}" "$image" bash -ec '"${@:3}"; chown -R "$1:$2" /out' \
    build "$(id -u)" "$(id -g)" "${action[@]}"
