"""Showing the recovery phrase needs the owner's PIN or password (ECO-2487)."""

import os
import subprocess
import sys
import unittest

from support import PIN, PKG, Web


class OwnerSecret(Web):
    def setUp(self):
        super().setUp()
        self.now = 1000.0
        # server.py shares the process-wide time module, so put the real clock back afterwards.
        self.addCleanup(setattr, self.s.time, "time", self.s.time.time)
        self.s.time.time = lambda: self.now

    def node_holds_a_seed(self):
        self.s.node = lambda path, **kw: {"seed": self.s.base58(b"alpha beta")}

    def ask(self, pin, **kw):
        return self.post("/api/seed", {"pin": pin}, **kw)

    def test_setup_requires_a_secret_of_at_least_six_characters(self):
        for bad in (None, "", "12345", 123456, "x" * 129):
            self.assertEqual(self.post("/api/setup", self.confirm_body(pin=bad))[0], 400, bad)
        good = " ".join(self.s.word_list()[:15])
        self.assertEqual(self.post("/api/setup", {"phrase": good})[0], 400)
        self.assertFalse(os.path.exists(self.s.CONF))

    def test_secret_is_stored_only_as_a_salted_hash(self):
        self.setup_box()
        text = open(self.s.OWNER_FILE).read()
        self.assertNotIn(PIN, text)
        self.assertEqual(os.stat(self.s.OWNER_FILE).st_mode & 0o777, 0o640)

    def test_phrase_is_refused_without_the_secret(self):
        self.setup_box()
        self.node_holds_a_seed()
        self.assertNotEqual(self.request("/api/seed")[0], 200)
        for body in ({}, {"pin": ""}, {"pin": "000000"}, {"pin": 482913}):
            code, j = self.post("/api/seed", body)
            self.assertEqual(code, 403, body)
            self.assertNotIn("phrase", j)
        self.assertEqual(self.request("/api/seed", {"pin": PIN}, csrf=False)[0], 403)
        self.assertEqual(self.ask(PIN), (200, {"phrase": "alpha beta"}))

    def test_box_without_a_secret_shows_nothing(self):
        self.put("etc/dcc.conf", "x")
        self.node_holds_a_seed()
        code, j = self.ask("anything")
        self.assertEqual(code, 403)
        self.assertIn("decentralos-node pin", j["error"])

    def test_five_wrong_tries_lock_even_the_right_secret_for_a_growing_time(self):
        self.setup_box()
        self.node_holds_a_seed()
        for _ in range(5):
            self.assertEqual(self.ask("wrong-1")[0], 403)
        self.assertEqual(self.ask(PIN)[0], 429)
        self.now += 61
        self.assertEqual(self.ask("wrong-1")[0], 403)
        self.now += 61
        self.assertEqual(self.ask(PIN)[0], 429)  # the second wait is twice as long
        self.now += 60
        self.assertEqual(self.ask(PIN)[0], 200)
        for _ in range(4):
            self.assertEqual(self.ask("wrong-1")[0], 403)
        self.assertEqual(self.ask(PIN)[0], 200)  # a correct entry starts the count again

    def test_lock_survives_a_restart(self):
        self.setup_box()
        for _ in range(5):
            self.ask("wrong-1")
        import support
        again = support.load_server(self.root)
        again.time.time = lambda: self.now
        self.assertEqual(again.check_owner_secret(PIN)[0], 429)

    def test_terminal_command_sets_a_new_secret(self):
        self.setup_box()
        for _ in range(5):
            self.ask("wrong-1")
        env = dict(os.environ, DCC_DATA_DIR=self.s.DATA_DIR)

        def set_pin(text):
            return subprocess.run([sys.executable, os.path.join(PKG, "server.py"), "set-pin"], input=text,
                                  env=env, capture_output=True, text=True, timeout=30).returncode

        self.assertNotEqual(set_pin("123\n123\n"), 0)
        self.assertNotEqual(set_pin("new-secret\nother-secret\n"), 0)
        self.assertEqual(set_pin("new-secret\nnew-secret\n"), 0)
        self.assertEqual(self.s.check_owner_secret("new-secret")[0], 200)


if __name__ == "__main__":
    unittest.main()
