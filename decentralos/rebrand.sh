#!/bin/bash

# Apply the user-visible DecentralOS rebrand to an Omarchy tree. Idempotent.
# Internals (omarchy-* commands, paths, env vars) are deliberately left alone
# so upstream merges stay clean; only the display name and artwork change.

set -euo pipefail
cd "$(dirname "$0")/.."

git grep -lIz -e 'Omarchy' -e 'OMARCHY INSTALL LOG' -e 'Linux by DHH' -- . ':!decentralos' ':!.github' |
  xargs -0 -r perl -pi -e '
    s/(?<![A-Za-z0-9])Omarchy(?![A-Za-z0-9])/DecentralOS/g;
    s/TARGET OMARCHY INSTALL LOG/TARGET DECENTRALOS INSTALL LOG/;
    s/(Beautiful, Fun & Agentic Linux) by DHH/$1/;
  '

# Artwork and hand-written files that replace upstream's wholesale.
cp -r decentralos/overlay/. .

# Manual chapters keep upstream's content, but not its name in their file names:
# 01-welcome-to-omarchy.md becomes 01-welcome-to-decentralos.md, and links to
# them follow. Command names such as omarchy-theme-set never end in .md, so
# they are left alone.
for chapter in manual/*omarchy*.md; do
  if [[ -e $chapter ]]; then
    mv "$chapter" "${chapter//omarchy/decentralos}"
  fi
done
perl -pi -e 's/\b(\d\d-[a-z0-9-]*?)omarchy([a-z0-9-]*\.md)/$1decentralos$2/g' README.md manual/*.md

# Ship the DecentralChain node: make our package repository known to pacman and
# add the node to the default package set. Our repository goes first, so the
# DecentralOS builds of the OS packages win over upstream's on every update.
siglevel="Optional TrustAll"
[[ ! -f decentralos/keys/decentralos.asc ]] || siglevel="Required DatabaseRequired"
for conf in $(git ls-files 'default/pacman/**pacman*.conf'); do
  grep -q '^\[decentralos\]' "$conf" && continue
  # The OS rc channel takes DecentralOS release candidates; stable and edge take
  # stable releases (docs/release-channels.md).
  release=packages
  [[ $conf != *pacman-rc.conf ]] || release=packages-rc
  SIGLEVEL="$siglevel" RELEASE="$release" perl -0pi -e 's/^\[omarchy\]/[decentralos]\nSigLevel = $ENV{SIGLEVEL}\nServer = https:\/\/github.com\/Decentral-America\/DecentralOS\/releases\/download\/$ENV{RELEASE}\n\n[omarchy]/m' "$conf"
done
grep -qx 'decentralchain-node' install/omarchy-base.packages || echo 'decentralchain-node' >>install/omarchy-base.packages

# DecentralOS publishes only the -dev OS packages, for every channel. Upstream's
# stable and rc package names would be taken from [omarchy] and replace
# DecentralOS with stock Omarchy.
perl -pi -e 's/^(\s*packages=)\(omarchy omarchy-settings\)$/$1(omarchy-dev omarchy-settings-dev)/' bin/omarchy-channel-set
# So the package names no longer tell the channels apart; the repositories do.
grep -q 'edge) echo edge' bin/omarchy-channel-current ||
  perl -0pi -e 's/; then\n  echo edge\nelif (pacman -Q omarchy omarchy-settings)/ || $1/;
    s/# omarchy-dev \/ omarchy-settings-dev are only.*?its first token\)\.\n/# DecentralOS installs the -dev packages on every channel, so the configured\n# repositories tell the channels apart.\n/s;
    s/^(\s*)rc\) echo rc ;;\n/$&$1edge) echo edge ;;\n/m' bin/omarchy-channel-current

# A node appliance shows its dashboard all day: never blank or lock the screen.
perl -pi -e 's/"screensaver": 150/"screensaver": 0/; s/"lock": 300/"lock": 0/' config/omarchy/shell.json

# DecentralOS ships on appliances whose owner plugs in their own keyboard and
# mouse after install, so USB approval stays off unless they turn it on in
# Setup > Security. Left on, it locks them out of the very keyboard needed to
# approve it.
# Upstream 4.5 removed USB approval altogether; then there is nothing to turn off.
if [[ -f install/config/usb-authorization.sh ]]; then
  perl -pi -e 's/^systemctl enable usbguard\.service$/systemctl disable usbguard.service/' install/config/usb-authorization.sh
fi

# Make the DecentralOS theme the default and put the node widget on the bar.
perl -pi -e 's/omarchy-theme-set "Tokyo Night"/omarchy-theme-set "DecentralOS"/' install/user/theme.sh
grep -q 'omarchy.decentralchain-node' config/omarchy/shell.json ||
  perl -0pi -e 's/("right": \[)(\r?\n)(\s*)\{/$1$2$3\{$2$3  "id": "omarchy.decentralchain-node"$2$3\},$2$3\{/' config/omarchy/shell.json
