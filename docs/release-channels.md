# Release channels

DecentralOS has two release channels. Each is a pacman repository published as the assets of one GitHub release, holding the node package and the DecentralOS builds of the OS packages.

| Channel | Built from | GitHub release |
|---|---|---|
| stable | `main` | `packages` |
| rc | `main-rc` | `packages-rc` (pre-release) |

## Mapping to the OS update channel

The OS update channel (_Update > Channel_, or `omarchy-channel-set`) decides which DecentralOS channel a box follows. It does so through the `[decentralos]` server in `/etc/pacman.conf`, which both system updates and the unattended node update read.

| OS update channel | DecentralOS channel |
|---|---|
| stable | stable |
| edge | stable |
| rc | rc |
| dev | stable (the source checkout is upstream Omarchy) |

Images built by the DecentralOS ISO workflow start on edge, so they follow stable releases.

All channels install `omarchy-dev` and `omarchy-settings-dev`, the only OS packages DecentralOS publishes.

## Publishing

1. Release candidate: `decentralos/release.sh rc`, then `git push origin main-rc`.
2. Stable: `decentralos/release.sh`, then `git push origin main`.

Publish a release candidate before anyone switches to rc: until `packages-rc` exists, a box on rc cannot refresh its package databases.

A box that moves from rc back to stable keeps its newer node package until stable catches up, because the unattended update only moves forward.

Stable is built again from source; it does not reuse the release candidate's binaries.
