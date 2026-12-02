# Decision: disk encryption and USB authorization defaults (ECO-333)

Date: 2026-12-02.

## Disk encryption

Options:

1. Encrypt every install and ask for the passphrase at boot (upstream default). A headless node then stays down after every power cut until someone types the passphrase.
2. Never encrypt. Unattended boot works; a stolen computer of any kind exposes its data.
3. Keep the installer default encrypted, and install DecentralNode One appliances with the installer's no-encryption option.
4. Encrypt and unlock automatically with the TPM. Needs confirmed hardware support and new installer work.

Choice: 3. The installer is unchanged.

Reason: general-purpose computers keep upstream's protection, and the appliance must come back by itself after a power cut.

Consequences: whoever takes a DecentralNode One can read its disk, including the node wallet seed. Owners should keep little DCC on the box and prefer leasing, which leaves funds in their own wallet. Revisit option 4 once the hardware's TPM is confirmed (ECO-336).

## USB device authorization

Options:

1. Leave it off by default (current, 2bd0c20d); owners turn it on in Setup > Security.
2. Restore upstream's default for interactive installs, authorizing the devices attached at install time.
3. Enable it everywhere.

Choice: 1.

Reason: appliance owners plug in their own keyboard and mouse after installation. With authorization on, the keyboard needed to approve it can be the one that is blocked.

Note: Omarchy 4.5.0 removes USB and Thunderbolt device approval entirely. Merging that release makes this choice moot, and the rebrand step then has nothing to change.

Consequences: a person with physical access can attach a USB device without approval. Anyone who uses DecentralOS as a desktop should turn authorization on. Revisit if approval becomes possible from the paired phone.
