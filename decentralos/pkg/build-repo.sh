#!/bin/bash

# Build the DecentralOS pacman repository: the packages in this folder plus the
# DecentralOS builds of the OS packages. Run on Arch (CI does this on every
# push to main or main-rc). Usage: decentralos/pkg/build-repo.sh [output-dir]
# RELEASE picks the channel's repository: packages (stable) or packages-rc.

set -euo pipefail
cd "$(dirname "$0")"

out=$(realpath -m "${1:-repo}")
release=${RELEASE:-packages}
base=https://github.com/Decentral-America/DecentralOS/releases/download/$release
mkdir -p "$out"
source ./source-paths.sh

for pkg in */PKGBUILD; do
  dir=$(dirname "$pkg")
  file=$(cd "$dir" && basename "$(makepkg --packagelist)")
  source_paths "$dir"
  sources=$(git ls-files -s -- "${sources_of[@]}" | git hash-object --stdin)
  # A version that is already published is reused, so only a bumped pkgver or
  # pkgrel triggers the slow node build. It is reused only if it was built from
  # these same sources, recorded next to it in <file>.sources.
  if curl -fsSL -o "$out/$file" "$base/$file"; then
    if [[ $(curl -fsSL "$base/$file.sources" || true) != "$sources" ]]; then
      echo "::error::$file is already published from different sources; raise pkgrel in $dir/PKGBUILD"
      exit 1
    fi
    echo "Reusing published $file"
  else
    rm -f "$out/$file"
    (cd "$dir" && PKGDEST="$out" makepkg --syncdeps --clean --force --noconfirm)
  fi
  echo "$sources" >"$out/$file.sources"
done

# Devices must always find our OS packages ahead of upstream's, so when a build
# fails keep serving the last published ones rather than dropping them.
if ! ./build-os-packages.sh "$out"; then
  echo "::warning::OS package build failed; keeping the previously published OS packages"
  rm -f "$out"/omarchy-*.pkg.tar.zst
  gh release download "$release" -R Decentral-America/DecentralOS -p 'omarchy-*.pkg.tar.zst' -D "$out" || true
fi

./sign-repo.sh "$out" "$base"
echo "Repository ready in $out"
