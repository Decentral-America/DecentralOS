#!/bin/bash

# Prove, with a throwaway key, that pacman accepts the signed repository and
# rejects a tampered package. Run as root in a disposable Arch container.

set -euo pipefail
here=$(dirname "$(realpath "$0")")
work=$(mktemp -d)
chmod 755 "$work"
repo=$work/repo
mkdir -p "$repo" "$work/pkg" "$work/db"

export GNUPGHOME=$work/maker
mkdir -m 700 "$GNUPGHOME"
gpg --batch --quiet --passphrase '' --quick-gen-key 'Throwaway test key' ed25519 sign 1d
gpg --armor --export >"$work/public.asc"
secret=$(gpg --batch --armor --export-secret-keys)
fpr=$(gpg --with-colons --list-keys | awk -F: '$1 == "fpr" { print $10; exit }')
unset GNUPGHOME

cat >"$work/pkg/PKGBUILD" <<'PKG'
pkgname=signing-probe
pkgver=1
pkgrel=1
arch=(any)
package() { install -d "$pkgdir/usr/share/signing-probe"; }
PKG
id build >/dev/null 2>&1 || useradd -m build
chown -R build "$work/pkg" "$repo"
(cd "$work/pkg" && sudo -u build env PKGDEST="$repo" makepkg --nodeps --force >/dev/null)

DECENTRALOS_PUBLIC_KEY=$work/public.asc DECENTRALOS_SIGNING_KEY=$secret bash "$here/sign-repo.sh" "$repo" >/dev/null
for f in "$repo"/decentralos.{db,files}; do
  cp --remove-destination "$(readlink -f "$f")" "$f"
  cp --remove-destination "$(readlink -f "$f.sig")" "$f.sig"
done

pacman-key --init >/dev/null 2>&1
pacman-key --add "$work/public.asc" >/dev/null 2>&1
pacman-key --lsign-key "$fpr" >/dev/null 2>&1
cat >"$work/pacman.conf" <<CONF
[options]
Architecture = auto

[decentralos]
SigLevel = Required DatabaseRequired
Server = file://$repo
CONF
fetch() {
  rm -rf "$work/db" "$work/cache"
  mkdir -p "$work/db/local" "$work/cache"
  pacman --config "$work/pacman.conf" --dbpath "$work/db" --cachedir "$work/cache" --gpgdir /etc/pacman.d/gnupg \
    --disable-sandbox --noconfirm -Syw signing-probe
}
fetch >/dev/null
echo "ok: signed repository and package accepted"
printf 'x' >>"$repo"/signing-probe-*.pkg.tar.zst
if fetch >/dev/null 2>&1; then
  echo "FAIL: a tampered package was accepted" >&2
  exit 1
fi
echo "ok: tampered package rejected"
