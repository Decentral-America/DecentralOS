"""Per-device hotspot key and hotspot shutdown (ECO-332)."""

import os
import re
import subprocess
import unittest
from unittest import mock

from support import PKG, Web


class Key(Web):
    def test_key_is_random_persisted_and_private(self):
        key = self.s.hotspot_key()
        self.assertRegex(key, r"^[a-hjkmnp-z2-9]{12}$")
        self.assertEqual(key, self.s.hotspot_key())
        self.assertEqual(os.stat(self.s.HOTSPOT_KEY_FILE).st_mode & 0o777, 0o640)
        os.remove(self.s.HOTSPOT_KEY_FILE)
        self.assertNotEqual(key, self.s.hotspot_key())

    def test_no_shared_password_remains(self):
        for name in ("server.py", "index.html"):
            text = open(os.path.join(PKG, name)).read()
            self.assertNotIn("HOTSPOT_PASSWORD", text)
            self.assertNotIn("<b>decentralchain</b>", text)

    def test_box_screen_gets_key_and_qr(self):
        self.net = {"ip": "", "kind": "none", "online": False}
        self.nmcli["--active"] = "decentralos-setup"
        j = self.get("/api/status")[1]
        self.assertEqual(j["hotspot_key"], self.s.hotspot_key())
        self.assertIn(self.s.hotspot_key(), str(j["alerts"]))
        self.assertIn("P:" + self.s.hotspot_key(), self.request("/api/qr?kind=hotspot")[2])

    def test_other_devices_never_see_the_key(self):
        self.net = {"ip": "", "kind": "none", "online": False}
        self.nmcli["--active"] = "decentralos-setup"
        j = self.get("/api/status", peer="192.168.1.9", cookie="dos=" + self.s.token())[1]
        self.assertNotIn(self.s.hotspot_key(), str(j))


class Lifecycle(Web):
    def offline(self):
        self.net = {"ip": "", "kind": "none", "online": False}
        self.nmcli["DEVICE,TYPE"] = "wlan0:wifi"

    def started(self):
        return [c for c in self.commands if "wifi hotspot" in c]

    def test_new_box_without_network_starts_it_with_the_device_key(self):
        self.offline()
        self.s.hotspot_tick()
        self.assertIn("password " + self.s.hotspot_key(), self.started()[0])

    def test_shut_down_and_forgotten_once_on_a_network(self):
        self.nmcli["--active"] = "decentralos-setup"
        self.nmcli["NAME connection show"] = "decentralos-setup"
        self.s.hotspot_tick()
        self.assertIn("nmcli connection down decentralos-setup", self.commands)
        self.assertIn("nmcli connection delete id decentralos-setup", self.commands)
        self.assertFalse(os.path.exists(self.s.RETIRED_FILE))

    def test_never_returns_after_setup_and_a_network(self):
        self.put("etc/dcc.conf", "x")
        self.s.hotspot_tick()
        self.offline()
        self.s.hotspot_tick()
        self.assertEqual(self.started(), [])

    def test_set_up_but_never_networked_box_keeps_offering_it(self):
        self.put("etc/dcc.conf", "x")
        self.offline()
        self.s.hotspot_tick()
        self.assertEqual(len(self.started()), 1)

    def test_not_offered_when_a_wifi_is_saved_or_being_joined(self):
        self.offline()
        self.s.joining = True
        self.s.hotspot_tick()
        self.s.joining = False
        self.nmcli["NAME,TYPE"] = "Home:802-11-wireless"
        self.s.hotspot_tick()
        self.assertEqual(self.started(), [])

    def failed_join(self, saved):
        self.nmcli["NAME connection show"] = saved
        with mock.patch.object(self.s.time, "sleep"), \
             mock.patch.object(self.s.subprocess, "run", return_value=subprocess.CompletedProcess([], 4)):
            self.s.join_wifi("Office", "wrong password")
        return "nmcli connection delete id Office" in self.commands

    def test_failed_join_forgets_the_network_it_added(self):
        self.assertTrue(self.failed_join("lo"))
        self.assertIn("Office", self.s.wifi_error)

    def test_failed_join_keeps_a_connection_that_was_already_there(self):
        self.assertFalse(self.failed_join("lo\nOffice"))
        self.assertIn("Office", self.s.wifi_error)


class Label(Web):
    def label(self):
        shims = os.path.join(self.root, "bin")
        for name, body in (("sudo", 'exec "$@"'), ("qrencode", 'echo "QR[${!#}]"')):
            os.chmod(self.put(f"bin/{name}", f"#!/bin/bash\n{body}\n"), 0o755)
        env = dict(os.environ, PATH=shims + ":" + os.environ["PATH"], DCC_DATA_DIR=self.s.DATA_DIR)
        return subprocess.run(["bash", os.path.join(PKG, "decentralos-node"), "label"],
                              capture_output=True, text=True, env=env, timeout=20)

    def test_label_prints_network_key_and_qr(self):
        key = self.s.hotspot_key()
        r = self.label()
        self.assertEqual(r.returncode, 0, r.stderr)
        for expected in ("DecentralOS-Setup", key, f"QR[WIFI:T:WPA;S:DecentralOS-Setup;P:{key};;]"):
            self.assertIn(expected, r.stdout)

    def test_label_before_first_boot_fails_clearly(self):
        r = self.label()
        self.assertEqual(r.returncode, 1)
        self.assertIn("No setup key yet", r.stderr)


if __name__ == "__main__":
    unittest.main()
