"""Only the peer-to-peer port is reachable from the internet (ECO-331)."""

import ipaddress
import os
import re
import unittest

PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(PKG)))


def commands(verb):
    with open(os.path.join(PKG, "decentralos-firewall.service")) as f:
        return [m.group(1) for m in (re.match(rf"ExecStart=-?/usr/bin/ufw {verb} (.+)", l.strip()) for l in f) if m]


def local_only(rule):
    """From a private network, or to the broadcast address, which routers do not forward."""
    words = rule.split()
    if "from" in words:
        return ipaddress.ip_network(words[words.index("from") + 1]).is_private
    return words[:2] == ["to", "255.255.255.255"]


class Firewall(unittest.TestCase):
    def test_only_the_p2p_port_is_open_to_the_internet(self):
        self.assertEqual([r for r in commands("allow") if not local_only(r)], ["6868/tcp"])

    def test_rules_opened_by_the_os_or_earlier_versions_are_removed(self):
        with open(os.path.join(ROOT, "install/config/firewall.sh")) as f:
            os_open = [r for r in re.findall(r"(?m)^ufw allow (\S+)$", f.read())]
        removed = commands("delete allow")
        for rule in os_open + ["67/udp", "5353/udp"]:
            self.assertIn(rule, removed)

    def test_setup_hotspot_and_local_dashboard_still_work(self):
        allowed = commands("allow")
        for rule in ("to 255.255.255.255 port 67 proto udp", "from 10.42.0.0/24 to any port 67 proto udp",
                     "from 192.168.0.0/16 to any port 6870 proto tcp", "from 192.168.0.0/16 to any port 5353 proto udp"):
            self.assertIn(rule, allowed)


if __name__ == "__main__":
    unittest.main()
