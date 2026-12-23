# shellcheck shell=bash
# What goes into a package, as git pathspecs: its folder without the tests, and
# the repository key, which decentralchain-node installs from decentralos/keys.
# Sets sources_of for the package folder name in $1. Sourced, not run.

source_paths() {
  sources_of=(":(top)decentralos/pkg/$1" ":(top,exclude)decentralos/pkg/$1/tests" ":(top)decentralos/keys")
}
