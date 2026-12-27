#!/usr/bin/env bash
# Read one GitHub Actions run from stdin before downloading any installer.
set -euo pipefail

build=$(jq -er '
  select(.path == ".github/workflows/build.yml" and .event == "push" and .conclusion == "success"
    and .head_repository.full_name == "ThinkFlowLab/openSkydive"
    and (.head_branch | test("^v[0-9A-Za-z._-]+\\z")))
  | [.head_branch, .head_sha] | @tsv')
IFS=$'\t' read -r tag sha <<<"$build"
commit=$(git rev-parse --verify "refs/tags/$tag^{commit}")
[[ "$commit" = "$sha" ]] || { echo "Tag does not match the installer build" >&2; exit 1; }
git merge-base --is-ancestor "$commit" origin/main || { echo "Tag outside main" >&2; exit 1; }
echo "$commit"
