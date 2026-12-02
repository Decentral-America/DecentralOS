# DecentralNode One: ports and Wi-Fi (not yet confirmed)

Nothing here is confirmed: no unit has been inspected (ECO-336). Do not publish a port list or Wi-Fi chipset until the output below is filled in from real hardware.

## Collect on a production unit running DecentralOS

```
cat /sys/class/dmi/id/{sys_vendor,product_name,board_name,bios_version}
lscpu | grep 'Model name'
lspci -nnk | grep -A3 -iE 'network|ethernet|usb|audio|vga'
lsusb -t
ip -br link
iw list | grep -A10 -E 'Supported interface modes|valid interface combinations'
for c in /sys/class/drm/card*-*; do echo "$c $(cat "$c/status")"; done
journalctl -k -b | grep -iE 'firmware|iwlwifi|rtw|mt79|ath1'
ls /sys/class/tpm
```

## Fill in

| Item | Value | Driver works on DecentralOS |
|---|---|---|
| USB ports (count, type, speed), counted on the case | | |
| Video outputs | | |
| Ethernet chipset and speed | | |
| Wi-Fi chipset and standard | | |
| Wi-Fi supports AP mode (needed for the setup hotspot) | | |
| Bluetooth | | |
| TPM (relevant to the disk encryption decision) | | |

Then update the /decentralnode page and close open question Q13 in its SOURCE-OF-TRUTH.md.
