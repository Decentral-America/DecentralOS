# Package signing

`decentralos/pkg/sign-repo.sh` signs every package and the repository database. It is off until the public key is committed; `decentralos/pkg/test-signing.sh` proves the flow with a throwaway key in CI.

## Turning it on (repository owner)

1. On an offline machine, create a signing key without a passphrase: `gpg --quick-gen-key 'DecentralOS packages' ed25519 sign 3y`. Keep a backup and the revocation certificate offline.
2. Add the private key as the Actions secret `DECENTRALOS_SIGNING_KEY`: `gpg --armor --export-secret-keys FPR | gh secret set DECENTRALOS_SIGNING_KEY -R Decentral-America/DecentralOS`.
3. Commit the public key as `decentralos/keys/decentralos.asc` and bump `pkgrel` in `decentralos/pkg/decentralchain-node/PKGBUILD`, so the new package carries the key.
4. Release in two steps so existing boxes stay updatable: first ship that package while their configuration is still `Optional TrustAll`. Installing it trusts the key and requires signatures from then on.
5. Before building new install images, add the key to the keyring in `DecentralOS-iso`; the rebranded pacman configurations require signatures once the public key is committed.

Verify on a box: `grep -A2 '^\[decentralos\]' /etc/pacman.conf` shows `Required DatabaseRequired`, and `sudo decentralos-node-update` succeeds.

## Rotating or revoking

Ship a release signed by the old key whose package contains the new one, then switch the secret.
