#!/bin/bash

# Fail when a package's sources differ from <base-ref> but its version is not
# higher: build-repo.sh would keep serving the published build, and devices only
# update on a higher version. Usage: decentralos/pkg/check-versions.sh <base-ref>

set -euo pipefail

base=$1
cd "$(git rev-parse --show-toplevel)"
source decentralos/pkg/source-paths.sh

version() {
  git show "$1:$2" 2>/dev/null | awk -F= '$1 == "pkgver" { v = $2 } $1 == "pkgrel" { r = $2 } END { if (v) print v "-" r }' || true
}

failed=0
for pkgbuild in decentralos/pkg/*/PKGBUILD; do
  name=$(basename "$(dirname "$pkgbuild")")
  source_paths "$name"
  if git diff --quiet "$base...HEAD" -- "${sources_of[@]}"; then
    continue
  fi
  old=$(version "$base" "$pkgbuild")
  new=$(version HEAD "$pkgbuild")
  # A package that is new on this branch has no version to beat.
  [[ -n $old ]] || continue
  if [[ $new == "$old" || $(printf '%s\n' "$old" "$new" | sort -V | tail -1) != "$new" ]]; then
    echo "::error file=$pkgbuild::$name changed but its version did not go up ($old -> $new). Raise pkgver or pkgrel."
    failed=1
  fi
done
exit $failed
