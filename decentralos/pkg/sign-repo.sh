#!/bin/bash

# Sign every package in a repository folder and build the signed database.
# Signing starts once the public key is committed as decentralos/keys/decentralos.asc;
# its private half comes from DECENTRALOS_SIGNING_KEY (armored, without a passphrase).
# Without a public key the database is built unsigned. See docs/package-signing.md.
# Usage: sign-repo.sh <repo-dir> [published-url]

set -euo pipefail

out=$(realpath -m "$1")
base=${2:-}
public=${DECENTRALOS_PUBLIC_KEY:-$(dirname "$(realpath "$0")")/../keys/decentralos.asc}

if [[ ! -f $public ]]; then
  echo "::warning::No signing key committed; the repository is NOT signed"
  repo-add --remove "$out/decentralos.db.tar.zst" "$out"/*.pkg.tar.zst
  exit 0
fi
if [[ -z ${DECENTRALOS_SIGNING_KEY:-} ]]; then
  echo "A public key is committed but DECENTRALOS_SIGNING_KEY is not set; refusing to publish unsigned." >&2
  exit 1
fi

GNUPGHOME=$(mktemp -d)
export GNUPGHOME
trap 'gpgconf --kill all 2>/dev/null || true; rm -rf "$GNUPGHOME"' EXIT
gpg --batch --quiet --import <<<"$DECENTRALOS_SIGNING_KEY"
fpr=$(gpg --batch --with-colons --show-keys "$public" | awk -F: '$1 == "fpr" { print $10; exit }')
gpg --batch --list-secret-keys "$fpr" >/dev/null 2>&1 || {
  echo "DECENTRALOS_SIGNING_KEY does not match the committed public key $fpr" >&2
  exit 1
}

for pkg in "$out"/*.pkg.tar.zst; do
  # A reused package keeps its published signature when that still verifies.
  if [[ ! -f $pkg.sig && -n $base ]]; then
    curl -fsSL -o "$pkg.sig" "$base/$(basename "$pkg").sig" || rm -f "$pkg.sig"
  fi
  if [[ ! -f $pkg.sig ]] || ! gpg --batch --quiet --verify "$pkg.sig" "$pkg" 2>/dev/null; then
    rm -f "$pkg.sig"
    gpg --batch --local-user "$fpr" --detach-sign --output "$pkg.sig" "$pkg"
  fi
done

repo-add --remove --sign --key "$fpr" "$out/decentralos.db.tar.zst" "$out"/*.pkg.tar.zst
