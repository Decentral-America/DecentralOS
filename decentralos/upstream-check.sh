#!/bin/bash

# Does the DecentralOS layer still apply on top of an upstream release?
# Merges the release into a throwaway worktree of the DecentralOS source branch,
# applies the rebrand and checks that every part of the layer took effect.
# Usage (in a DecentralOS or DecentralOS-iso clone):
#   upstream-check.sh <base-ref> <upstream-ref> [--keep-branch NAME]
# Exit: 0 applies cleanly (or already merged), 1 merge conflict, 2 layer broke.

set -euo pipefail

base=$1 upstream=$2 keep=""
[[ ${3:-} == --keep-branch ]] && keep=$4

if git merge-base --is-ancestor "$upstream" "$base"; then
  echo "merged: $upstream is already part of $base"
  exit 0
fi

work=$(mktemp -d)
trap 'git worktree remove --force "$work/tree" 2>/dev/null || true; rm -rf "$work"' EXIT
git worktree add -q --detach "$work/tree" "$base"
cd "$work/tree"

if ! git merge -q --no-edit "$upstream" >/dev/null 2>&1; then
  echo "conflict: $upstream does not merge into $base"
  git diff --name-only --diff-filter=U
  exit 1
fi
if [[ -n $keep ]]; then
  git branch -f "$keep" HEAD
fi

# The rebrand edits upstream files by pattern, so an upstream change can make it do nothing.
if [[ -f decentralos/rebrand.sh ]]; then
  broken=()
  if ! decentralos/rebrand.sh >/dev/null; then
    broken+=("rebrand.sh failed")
  else
    for conf in $(git ls-files 'default/pacman/**pacman*.conf'); do
      grep -q '^\[decentralos\]' "$conf" || broken+=("no [decentralos] repository in $conf")
    done
    grep -q '/download/packages-rc$' default/pacman/pacman-rc.conf || broken+=("rc channel not mapped")
    ! grep -q 'packages=(omarchy omarchy-settings)' bin/omarchy-channel-set ||
      broken+=("channel switch installs stock Omarchy packages")
    grep -q 'edge) echo edge' bin/omarchy-channel-current || broken+=("channel detection not applied")
    grep -qx decentralchain-node install/omarchy-base.packages || broken+=("node package not in the default set")
    if [[ -f install/config/usb-authorization.sh ]]; then
      grep -q '^systemctl disable usbguard\.service$' install/config/usb-authorization.sh ||
        broken+=("USB authorization default not applied")
    fi
    grep -q '"screensaver": 0' config/omarchy/shell.json || broken+=("screensaver still on")
    grep -q '"lock": 0' config/omarchy/shell.json || broken+=("screen lock still on")
  fi
  if ((${#broken[@]})); then
    printf 'broken: %s\n' "${broken[@]}"
    exit 2
  fi
fi
echo "clean: $upstream applies on $base"
