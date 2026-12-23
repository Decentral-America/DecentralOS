"""First-run setup: backup confirmation, restore (ECO-325) and the network selector (ECO-2134)."""

import os
import unittest

from support import PIN, Web


class Backup(Web):
    def configured(self):
        return os.path.exists(self.s.CONF)

    def seed(self):
        line = next(l for l in open(self.s.SECRET_FILE) if "seed =" in l)
        return self.s.unbase58(line.split('"')[1]).decode()

    def test_phrase_comes_with_distinct_positions_to_confirm(self):
        code, j = self.get("/api/setup/phrase")
        self.assertEqual(code, 200)
        self.assertEqual(len(j["phrase"].split()), 15)
        self.assertEqual(len(set(j["confirm"])), 4)
        self.assertEqual(j, self.get("/api/setup/phrase")[1])

    def test_setup_without_confirmation_is_refused(self):
        self.get("/api/setup/phrase")
        for body in ({}, {"confirm": True}, {"words": {}}, {"words": ["a"]}, {"words": {"1": "zzz"}}):
            self.assertEqual(self.post("/api/setup", body)[0], 400, body)
        self.assertFalse(self.configured())

    def test_one_wrong_word_is_refused(self):
        body = self.confirm_body()
        body["words"][next(iter(body["words"]))] = "zzzz"
        self.assertEqual(self.post("/api/setup", body)[0], 400)
        self.assertFalse(self.configured())

    def test_confirmed_backup_starts_the_node_with_that_phrase(self):
        phrase = self.get("/api/setup/phrase")[1]["phrase"]
        body = self.confirm_body()
        body["words"] = {k: f" {v.upper()} " for k, v in body["words"].items()}
        self.assertEqual(self.post("/api/setup", body)[0], 200)
        self.assertEqual(self.seed(), phrase)
        self.assertEqual(self.get("/api/setup/phrase")[0], 409)
        self.assertEqual(self.post("/api/setup", body)[0], 409)

    def test_confirm_without_a_shown_phrase_asks_to_reload(self):
        self.assertEqual(self.post("/api/setup", {"words": {"1": "a"}})[0], 409)

    def test_new_phrase_cannot_skip_confirmation_through_restore(self):
        phrase = self.get("/api/setup/phrase")[1]["phrase"]
        self.assertEqual(self.post("/api/setup", {"phrase": phrase})[0], 400)
        self.assertFalse(self.configured())

    def test_restore_is_validated(self):
        words = self.s.word_list()
        good = words[:15]
        for bad, hint in ((good[:14], "14"), (good + good[:1], "16"), (good[:14] + ["qqqq"], "qqqq")):
            code, j = self.post("/api/setup", {"phrase": " ".join(bad)})
            self.assertEqual(code, 400)
            self.assertIn(hint, j["error"])
        self.assertEqual(self.post("/api/setup", {"phrase": 5})[0], 400)
        self.assertFalse(self.configured())

    def test_restore_normalises_spacing_and_capitals(self):
        good = " ".join(self.s.word_list()[:15])
        self.assertEqual(self.post("/api/setup", {"phrase": "  " + good.title().replace(" ", " \n "), "pin": PIN})[0], 200)
        self.assertEqual(self.seed(), good)

    def test_files_are_private(self):
        self.setup_box()
        for path in (self.s.CONF, self.s.SECRET_FILE, self.s.API_KEY_FILE):
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o640, path)


class Secrets(Web):
    def test_config_holds_no_wallet_secret_only_the_credential_include(self):
        self.setup_box()
        conf = open(self.s.CONF).read()
        self.assertNotRegex(conf, r"(?m)^\s*(password|seed)\s*=")
        self.assertIn('include required(file("/run/credentials/decentralchain-node.service/wallet.conf"))', conf)
        self.assertEqual(self.s.selected_chain(), "mainnet")


class Networks(Web):
    def test_mainnet_is_the_default(self):
        self.setup_box()
        self.assertIn('conf/mainnet.conf"', open(self.s.CONF).read())

    def test_testnet_selects_conf_and_public_api(self):
        self.setup_box(network="testnet")
        self.assertIn('conf/testnet.conf"', open(self.s.CONF).read())
        self.assertEqual(self.s.selected_chain(), "testnet")
        self.assertEqual(self.s.public_api(), "https://testnet-node.decentralchain.io")
        self.assertEqual(self.get("/api/status")[1]["network"], "testnet")

    def test_unknown_and_unlaunched_networks_are_refused(self):
        for name in ("devnet", "../mainnet", "stagenet"):
            self.assertEqual(self.post("/api/setup", self.confirm_body(network=name))[0], 400, name)
        self.assertFalse(os.path.exists(self.s.CONF))

    def test_status_lists_what_can_be_chosen(self):
        nets = {n["name"]: n["available"] for n in self.get("/api/status")[1]["networks"]}
        self.assertEqual(nets, {"mainnet": True, "testnet": True, "stagenet": False})

    def test_network_view_never_mixes_chains(self):
        self.s.chain = {"online": True, "height": 5, "network": "mainnet"}
        self.setup_box(network="testnet")
        self.assertNotIn("height", self.get("/api/status")[1]["chain"])

    def test_public_picture_is_read_from_the_selected_network(self):
        self.setup_box(network="testnet")
        bases = []

        def node(path, base=None, **kw):
            bases.append(base)
            if path == "/blocks/height":
                return {"height": 200}
            return [{"height": h, "timestamp": h * 30000, "transactionCount": 0, "generator": "g"} for h in (199, 200)]

        self.s.node = node
        self.s.refresh_chain()
        self.assertEqual(set(bases), {"https://testnet-node.decentralchain.io"})
        self.assertEqual((self.s.chain["network"], self.s.chain["block_seconds"]), ("testnet", 30))


if __name__ == "__main__":
    unittest.main()
