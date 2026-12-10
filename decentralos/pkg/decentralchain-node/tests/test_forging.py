"""Forging address, balances and incoming leases on the dashboard (ECO-326)."""

import time
import unittest

from support import Web

ME = "31me"
DCC = 10**8


class Forging(Web):
    def fake(self, effective, generating, leases=(), behind=0, lease_error=False):
        def node(path, **kw):
            if path == "/node/status":
                return {"blockchainHeight": 100}
            if path == "/peers/connected":
                return {"peers": [1]}
            if path.startswith("/blocks/headers"):
                return {"timestamp": (time.time() - behind) * 1000}
            if path == "/node/version":
                return {"version": "v"}
            if path == "/addresses":
                return [ME]
            if path == "/addresses/balance/details/" + ME:
                return {"regular": 5 * DCC, "generating": generating * DCC, "effective": effective * DCC}
            if path == "/leasing/active/" + ME:
                if lease_error:
                    raise OSError()
                return list(leases)
            raise AssertionError(path)

        self.put("etc/dcc.conf", 'include file("/x/conf/testnet.conf")')
        self.s.node = node
        return self.get("/api/status")[1]

    def test_only_active_incoming_leases_are_counted(self):
        lease = {"id": "a", "sender": "31other", "recipient": ME, "amount": 700 * DCC, "height": 5, "status": "active"}
        s = self.fake(705, 0, [lease, dict(lease, id="b", sender=ME, recipient="31x"),
                               dict(lease, id="c", status="canceled")])
        self.assertEqual([l["id"] for l in s["forging"]["leases"]], ["a"])
        self.assertEqual(s["forging"]["leased_in"], 700)
        self.assertEqual((s["address"], s["balance"], s["forging"]["effective"]), (ME, 5, 705))

    def test_stages(self):
        for args, stage, missing in (((10, 0, (), 9999), "sync", 990), ((10, 0), "fund", 990),
                                     ((1000, 0), "maturing", 0), ((1500, 1500), "forging", 0)):
            self.s._cache.clear()
            s = self.fake(*args)
            self.assertEqual((s["forging"]["stage"], s["forging"]["missing"]), (stage, missing), args)

    def test_lease_lookup_failure_does_not_mark_the_node_offline(self):
        s = self.fake(10, 0, lease_error=True)
        self.assertEqual(s["state"], "synced")
        self.assertIsNone(s["forging"]["leases"])


if __name__ == "__main__":
    unittest.main()
