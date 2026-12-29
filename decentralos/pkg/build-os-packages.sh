#!/bin/bash

# Build the OS itself (this checkout, with decentralos/rebrand.sh already applied)
# into packages, using upstream's own package recipes. Publishing these in our
# repository is what keeps a system update from replacing DecentralOS with
# stock Omarchy. Usage: build-os-packages.sh <output-dir>

set -euo pipefail

out=$(realpath -m "$1")
src=$(git -C "$(dirname "$0")" rev-parse --show-toplevel)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# The recipes are pinned: upstream changes them for newer Omarchy sources than ours. Raise this together
# with an upstream merge (and the omarchy-pkgs ref in DecentralOS-iso's workflow).
PKGS_REF=7b8356517ba0d80f2b21b3c3f97cd9336789bed8
git init -q "$work/pkgs"
git -C "$work/pkgs" fetch -q --depth 1 https://github.com/omacom/omarchy-pkgs "$PKGS_REF"
git -C "$work/pkgs" checkout -q FETCH_HEAD

# Same version as upstream's recipe, with a release number that only ever grows.
rel=$(date -u +%Y%m%d%H%M)
for pkg in omarchy-settings-dev omarchy-dev; do
  cd "$work/pkgs/pkgbuilds/$pkg"
  sed -i "s/^pkgrel=.*/pkgrel=$rel/" PKGBUILD
  # MIT: every copy of Omarchy keeps its copyright and permission notice, and
  # upstream's recipes do not install it.
  cat >>PKGBUILD <<'LICENSE_NOTICE'

eval "upstream_$(declare -f package)"
package() {
  upstream_package
  install -Dm644 "$OMARCHY_SRC/LICENSE" "$pkgdir/usr/share/licenses/$pkgname/LICENSE"
}
LICENSE_NOTICE
  OMARCHY_SRC="$src" PKGDEST="$out" makepkg --noconfirm --skippgpcheck --skipchecksums --nodeps -f
done
