# Chain snapshots

A new DecentralOS node can import a published copy of the chain during first-run setup, then sync the rest from peers. The code is `decentralos/pkg/decentralchain-node/snapshot.py`. It is off until a URL is configured in `/etc/decentralchain/snapshot.env`.

## Publishing

Run on a synced node of the target network. It stops the node, packs `data/` only (never the wallet, config or keys), writes `manifest.json` (network, genesis, height, block id, size, sha256), signs it when a key is given, and starts the node again.

```
sudo python3 /usr/share/decentralos/dashboard/snapshot.py publish --network testnet --out /srv/snapshots/testnet --gpg-key KEYID
```

Serve the output directory over https. The signing key lives only in the publisher's gpg keyring, never in this repository.

## Enabling the import on boxes

Set `SNAPSHOT_URL_<NETWORK>` to the served directory and `SNAPSHOT_KEYRING` to the exported public key (`gpg --export KEYID > snapshot-key.gpg`). Unsigned manifests are refused unless `SNAPSHOT_ALLOW_UNSIGNED=yes`, and then only over https.

## What the import checks

Signature, network, chain id and genesis against the packaged config, the block id at the snapshot height against the public node when reachable, free space, archive size and sha256, and safe paths while unpacking. On any failure the box logs the reason, shows it on the dashboard and syncs from the first block.
