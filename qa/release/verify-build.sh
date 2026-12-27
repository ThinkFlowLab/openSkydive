#!/usr/bin/env bash
# Read one GitHub Actions run from stdin before downloading any installer.
set -euo pipefail

expected='"success"'
if [[ "${1:-}" = --requested ]]; then expected=null; fi
build=$(jq -er --argjson expected "$expected" '
  select(.path == ".github/workflows/build.yml" and .event == "push" and .conclusion == $expected
    and .head_repository.full_name == "ThinkFlowLab/openSkydive"
    and (.head_branch | test("^v[^/]*\\z")))
  | [.head_branch, .head_sha] | @tsv') || { echo "Expected a release tag push from Build installers with the required result" >&2; exit 1; }
IFS=$'\t' read -r tag sha <<<"$build"
git check-ref-format "refs/tags/$tag" || { echo "Invalid release tag" >&2; exit 1; }
commit=$(git rev-parse --verify "refs/tags/$tag^{commit}")
[[ "$commit" = "$sha" ]] || { echo "Tag does not match the installer build" >&2; exit 1; }
git merge-base --is-ancestor "$commit" origin/main || { echo "Tag outside main" >&2; exit 1; }
echo "$commit"
