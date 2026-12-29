"""Sync health: height lag against the public node, peers, and the alerts that go with them."""

import time
import unittest

from support import Base

LAGGING = "Your node is behind the network"
ALONE = "Not connected to any other nodes yet"


class SyncHealth(Base):
    def setUp(self):
        super().setUp()
        self.put("etc/dcc.conf", 'include required("/usr/share/decentralchain/conf/testnet.conf")\n')
        self.height, self.peers, self.age = 1000, 3, 30
        self.public = 1000  # None: the public node does not answer
        self.s.node = self.node

    def node(self, path, key=None, timeout=3, base=None):
        if base:  # the public node
            if self.public is None:
                raise OSError("public node unreachable")
            if path == "/blocks/height":
                return {"height": self.public}
            if path.startswith("/blocks/headers/seq/"):
                now = int(time.time() * 1000)
                return [{"height": h, "timestamp": now - (self.public - h) * 60000, "transactionCount": 0,
                         "generator": "3N"} for h in (self.public - 1, self.public)]
        replies = {
            "/node/status": {"blockchainHeight": self.height},
            "/peers/connected": {"peers": [{}] * self.peers},
            "/blocks/headers/last": {"timestamp": (time.time() - self.age) * 1000},
            "/blocks/headers/at/1": {"timestamp": (time.time() - 10**6) * 1000},
            "/node/version": {"version": "test"},
            "/addresses": [],
        }
        return replies[path]

    def refresh(self, times=1):
        """What the watcher thread does every 30 seconds."""
        for _ in range(times):
            self.s.refresh_chain()
            self.s.track_lag()
        return self.s.status()

    def titles(self, status):
        return [a["title"] for a in status["alerts"]]

    def test_lag_is_the_public_height_minus_the_local_one(self):
        self.public = 1004
        s = self.refresh()
        self.assertEqual((s["state"], s["lag"]), ("synced", 4))

    def test_a_node_ahead_of_the_cached_view_is_not_behind(self):
        self.public = 999
        self.assertEqual(self.refresh()["lag"], 0)

    def test_warning_needs_more_than_the_threshold_on_consecutive_refreshes(self):
        self.public = self.height + self.s.LAG_BLOCKS
        self.assertNotIn(LAGGING, self.titles(self.refresh(self.s.LAG_REFRESHES)))
        self.public += 1
        for _ in range(self.s.LAG_REFRESHES - 1):
            self.assertNotIn(LAGGING, self.titles(self.refresh()))
        self.assertIn(LAGGING, self.titles(self.refresh()))

    def test_asking_for_status_does_not_count_as_a_refresh(self):
        self.public = 1500
        self.refresh()
        for _ in range(5):
            self.assertNotIn(LAGGING, self.titles(self.s.status()))

    def test_lag_is_unknown_when_the_public_node_stops_answering(self):
        self.public = 1500
        self.assertIn(LAGGING, self.titles(self.refresh(2)))
        self.public = None
        s = self.refresh()
        self.assertEqual(s["chain"]["height"], 1500)  # the old height is still shown, but not compared
        self.assertIsNone(s["lag"])
        self.assertNotIn(LAGGING, self.titles(s))
        self.public = 1500  # the count starts again
        self.assertNotIn(LAGGING, self.titles(self.refresh()))

    def test_lag_is_unknown_for_another_networks_view(self):
        self.s.chain = {"online": True, "network": "mainnet", "height": 5000}
        self.assertIsNone(self.s.status()["lag"])

    def test_lag_is_unknown_when_the_local_node_does_not_answer(self):
        self.refresh()

        def down(path, **kw):
            raise OSError("node stopped")

        self.s.node = down
        self.assertIsNone(self.s.status()["lag"])

    def test_no_peers_and_falling_behind_raise_both_alerts_and_both_clear(self):
        self.assertEqual(self.titles(self.refresh()), ["Not earning rewards yet"])
        # Peer traffic stops: the last block grows old and the network moves on.
        self.peers, self.age, self.public = 0, 900, 1015
        s = self.refresh(2)
        self.assertEqual((s["state"], s["lag"], s["peers"]), ("syncing", 15, 0))
        self.assertIn(LAGGING, self.titles(s))
        self.assertIn(ALONE, self.titles(s))
        # Traffic returns and the node catches up; no further public refresh is needed.
        self.peers, self.age, self.height = 3, 30, 1015
        s = self.s.status()
        self.assertEqual(s["lag"], 0)
        self.assertNotIn(LAGGING, self.titles(s))
        self.assertNotIn(ALONE, self.titles(s))


if __name__ == "__main__":
    unittest.main()
