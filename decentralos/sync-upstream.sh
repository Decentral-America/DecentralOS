#!/bin/bash

# Pull the latest upstream Omarchy into dev. Usage: decentralos/sync-upstream.sh [upstream-branch]

set -euo pipefail
cd "$(dirname "$0")/.."

git fetch upstream
git checkout -q dev
git merge --no-edit "upstream/${1:-quattro}"
