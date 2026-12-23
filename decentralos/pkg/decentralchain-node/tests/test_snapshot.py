"""Publishing and importing chain snapshots (ECO-328)."""

import hashlib
import io
import json
import os
import shutil
import subprocess
import tarfile
import unittest
from pathlib import Path

from support import GENESIS, Web

import snapshot

CHAIN_ID, GENESIS_ID = GENESIS["testnet"]


class Case(Web):
    def setUp(self):
        super().setUp()
        self.src = os.path.join(self.root, "publisher")
        self.out = os.path.join(self.root, "out")
        self.dest = self.s.DATA_DIR
        self.put("publisher/data/000001.sst", "blocks")
        self.put("publisher/data/sub/CURRENT", "x")
        self.put("publisher/data/LOCK", "")
        self.put("publisher/wallet/wallet.dat", "SECRET")
        self.put("publisher/dashboard-token", "SECRET")
        self.conf = os.path.join(self.root, "share/conf/testnet.conf")
        self.order = []

    def api(self, path):
        if path == "/blocks/headers/at/1":
            return {"signature": GENESIS_ID}
        if path == "/blocks/headers/last":
            return {"height": 500}
        if path == "/blocks/headers/at/490":
            return {"id": "block490", "stateHash": "state490"}
        if path == "/node/version":
            return {"version": "v1"}
        raise AssertionError(path)

    def publish(self, **kw):
        kw.setdefault("stop", lambda: self.order.append("stop"))
        kw.setdefault("start", lambda: self.order.append("start"))
        return snapshot.publish(self.src, self.out, "testnet", api=self.api, **kw)

    def bootstrap(self, **kw):
        kw.setdefault("allow_unsigned", True)
        kw.setdefault("public", None)
        return snapshot.bootstrap(Path(self.out).as_uri(), self.dest, "testnet", self.conf, **kw)

    def rewrite(self, **changes):
        path = os.path.join(self.out, "manifest.json")
        m = json.load(open(path))
        m.update(changes)
        json.dump(m, open(path, "w"))
        return m

    def nothing_imported(self):
        self.assertEqual(sorted(os.listdir(self.dest)), [])


class Publish(Case):
    def test_manifest_and_archive_hold_only_chain_data(self):
        m = self.publish()
        self.assertEqual(self.order, ["stop", "start"])
        self.assertEqual((m["height"], m["block_id"], m["state_hash"], m["chain_id"], m["genesis"]),
                         (490, "block490", "state490", CHAIN_ID, GENESIS_ID))
        blob = open(os.path.join(self.out, m["archive"]), "rb").read()
        self.assertEqual(m["sha256"], hashlib.sha256(blob).hexdigest())
        names = tarfile.open(os.path.join(self.out, m["archive"])).getnames()
        self.assertIn("data/000001.sst", names)
        self.assertFalse([n for n in names if "wallet" in n or "token" in n or n.endswith("LOCK")])

    def test_node_is_restarted_when_packing_fails(self):
        os.symlink("/etc/hosts", os.path.join(self.src, "data/link"))
        with self.assertRaises(snapshot.SnapshotError):
            self.publish()
        self.assertEqual(self.order, ["stop", "start"])
        self.assertFalse(os.path.exists(os.path.join(self.out, "manifest.json")))

    def test_secrets_inside_the_data_directory_stop_publication(self):
        self.put("publisher/data/wallet.dat", "SECRET")
        with self.assertRaises(snapshot.SnapshotError):
            self.publish()


class Import(Case):
    def setUp(self):
        super().setUp()
        self.manifest = self.publish()

    def test_round_trip(self):
        self.assertEqual(self.bootstrap(), 490)
        self.assertEqual(os.listdir(self.dest), ["data"])
        self.assertEqual(open(os.path.join(self.dest, "data/000001.sst")).read(), "blocks")

    def refused(self, text, **kw):
        with self.assertRaisesRegex(snapshot.SnapshotError, text):
            self.bootstrap(**kw)

    def test_unsigned_is_refused_by_default(self):
        self.refused("signature", allow_unsigned=False)
        self.nothing_imported()

    def test_unsigned_over_plain_http_is_refused(self):
        with self.assertRaisesRegex(snapshot.SnapshotError, "https"):
            snapshot.bootstrap("http://example.invalid/s", self.dest, "testnet", self.conf, allow_unsigned=True)

    def test_checksum_mismatch(self):
        self.rewrite(sha256="0" * 64)
        self.refused("checksum")
        self.nothing_imported()

    def test_wrong_chain(self):
        for change in ({"chain_id": "?"}, {"genesis": "other"}, {"network": "mainnet"}):
            original = dict(self.manifest)
            self.rewrite(**change)
            self.refused("different network")
            self.rewrite(**original)
        self.nothing_imported()

    def test_fork_disagreeing_with_public_node(self):
        self.refused("does not match", public=lambda path: {"id": "elsewhere"})
        self.nothing_imported()

    def test_unreachable_public_node_does_not_block(self):
        def public(path):
            raise OSError()

        self.assertEqual(self.bootstrap(public=public), 490)

    def test_archive_name_cannot_leave_the_url(self):
        self.rewrite(archive="../x.tar.gz")
        self.refused("manifest")

    def test_existing_chain_data_is_never_overwritten(self):
        self.put("lib/data/keep", "mine")
        self.refused("already")
        self.assertEqual(os.listdir(os.path.join(self.dest, "data")), ["keep"])

    def hostile(self, name, kind=tarfile.REGTYPE, link="", size=1):
        path = os.path.join(self.out, self.manifest["archive"])
        with tarfile.open(path, "w:gz") as tar:
            info = tarfile.TarInfo(name)
            info.type, info.linkname = kind, link
            info.size = size if kind == tarfile.REGTYPE else 0
            tar.addfile(info, io.BytesIO(b"x" * info.size) if info.size else None)
        blob = open(path, "rb").read()
        self.rewrite(sha256=hashlib.sha256(blob).hexdigest(), size=len(blob))

    def test_unsafe_archives_are_refused(self):
        for args in (("data/../../evil",), ("/etc/evil",), ("wallet/wallet.dat",), ("data/l", tarfile.SYMTYPE, "/etc"),
                     ("data/h", tarfile.LNKTYPE, "data/x"), ("data/f", tarfile.FIFOTYPE),
                     ("data/big", tarfile.REGTYPE, "", 10**6)):
            self.hostile(*args)
            self.refused("unsafe")
            self.nothing_imported()
        self.assertFalse(os.path.exists(os.path.join(self.root, "evil")))


@unittest.skipUnless(shutil.which("gpg") and shutil.which("gpgv"), "gpg is not installed")
class Signed(Case):
    def setUp(self):
        super().setUp()
        home = os.path.join(self.root, "gnupg")
        os.makedirs(home, mode=0o700)
        old = os.environ.get("GNUPGHOME")
        os.environ["GNUPGHOME"] = home
        self.addCleanup(lambda: os.environ.update(GNUPGHOME=old) if old else os.environ.pop("GNUPGHOME"))
        self.addCleanup(subprocess.run, ["gpgconf", "--kill", "all"], capture_output=True)
        subprocess.run(["gpg", "--batch", "--passphrase", "", "--quick-generate-key", "snap@test", "ed25519", "sign"],
                       check=True, capture_output=True)
        self.keyring = os.path.join(self.root, "pub.gpg")
        subprocess.run(["gpg", "--batch", "-o", self.keyring, "--export", "snap@test"], check=True)
        self.publish(gpg_key="snap@test")

    def test_good_signature(self):
        self.assertEqual(self.bootstrap(allow_unsigned=False, keyring=self.keyring), 490)

    def test_tampered_manifest(self):
        self.rewrite(height=491)
        with self.assertRaisesRegex(snapshot.SnapshotError, "signature"):
            self.bootstrap(allow_unsigned=True, keyring=self.keyring)
        self.nothing_imported()


class FirstRun(Case):
    def configure(self):
        self.put("etc/snapshot.env", f"# c\nSNAPSHOT_URL_TESTNET={Path(self.out).as_uri()}\nSNAPSHOT_ALLOW_UNSIGNED=yes\n")
        self.s.public_node = lambda name: None
        self.threads = []
        self.s.start_finish = lambda: self.threads.append(1)

    def test_off_when_no_url_is_configured(self):
        self.setup_box(network="testnet")
        self.assertTrue(os.path.exists(self.s.CONF))

    def test_node_config_appears_only_after_the_import(self):
        self.publish()
        self.configure()
        self.setup_box(network="testnet")
        self.assertFalse(os.path.exists(self.s.CONF))
        s = self.get("/api/status")[1]
        self.assertEqual((s["configured"], s["state"], s["network"]), (True, "importing", "testnet"))
        self.assertEqual(self.post("/api/setup", {})[0], 409)
        self.assertEqual(self.threads, [1])
        self.s.finish_setup()
        self.assertTrue(os.path.exists(self.s.CONF))
        self.assertFalse(os.path.exists(self.s.PENDING_CONF))
        self.assertTrue(os.path.exists(os.path.join(self.dest, "data/000001.sst")))

    def test_failed_import_falls_back_to_syncing_from_genesis(self):
        self.configure()  # nothing was published at that URL
        self.setup_box(network="testnet")
        self.s.finish_setup()
        self.assertTrue(os.path.exists(self.s.CONF))
        self.assertFalse(os.path.exists(os.path.join(self.dest, "data")))
        self.assertIn("first block", str(self.get("/api/status")[1]["alerts"]))


if __name__ == "__main__":
    unittest.main()
