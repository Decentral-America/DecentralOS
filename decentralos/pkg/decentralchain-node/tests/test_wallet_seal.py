"""The wallet password and seed are kept only as an encrypted systemd credential (ECO-329)."""

import base64
import os
import shutil
import subprocess
import tempfile
import unittest

PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INCLUDE = 'include required(file("/run/credentials/decentralchain-node.service/wallet.conf"))'
LEGACY = '''include file("/usr/share/decentralchain/conf/mainnet.conf")

dcc {
  wallet {
    password = "0f1e2d"
    seed = "3yZe7d"
  }

  rest-api {
    api-key-hash = "abc"
  }
}
'''


class Seal(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.etc = os.path.join(self.root, "etc")
        self.sealed = os.path.join(self.root, "lib", "wallet.cred")
        os.makedirs(self.etc)
        os.makedirs(os.path.join(self.root, "bin"))
        self.stub("setpriv", 'while [[ $1 != -- ]]; do shift; done; shift; exec "$@"')
        # "encrypts" by base64, so the test can see what went in
        self.stub("systemd-creds", '[[ $2 == --name=wallet.conf ]] || exit 9\n'
                                   'if [[ $1 == decrypt ]]; then base64 -d <"$3"; exit; fi\n'
                                   '[[ $1 == encrypt && $3 == - ]] || exit 9\n'
                                   '[[ -z ${FAIL_SEAL:-} ]] || exit 1\n'
                                   'if [[ -n ${BAD_SEAL:-} ]]; then echo other | base64 >"$4"; else base64 >"$4"; fi')

    def stub(self, name, body):
        path = os.path.join(self.root, "bin", name)
        with open(path, "w") as f:
            f.write("#!/bin/bash\n" + body + "\n")
        os.chmod(path, 0o755)

    def put(self, name, text):
        with open(os.path.join(self.etc, name), "w") as f:
            f.write(text)

    def read(self, name):
        with open(os.path.join(self.etc, name)) as f:
            return f.read()

    def unsealed(self):
        with open(self.sealed, "rb") as f:
            return base64.b64decode(f.read()).decode()

    def seal(self, **env):
        env = dict(os.environ, PATH=os.path.join(self.root, "bin") + os.pathsep + os.environ["PATH"],
                   DCC_CONF_DIR=self.etc, DCC_SEALED_WALLET=self.sealed, **env)
        return subprocess.run(["bash", os.path.join(PKG, "decentralos-wallet-seal")], env=env,
                              capture_output=True, text=True)

    def ok(self):
        r = self.seal()
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_new_secret_is_encrypted_and_the_plain_file_removed(self):
        self.put("wallet.conf", 'dcc.wallet {\n  seed = "abc"\n}\n')
        self.ok()
        self.assertIn('seed = "abc"', self.unsealed())
        self.assertFalse(os.path.exists(os.path.join(self.etc, "wallet.conf")))

    def test_box_set_up_by_an_earlier_version_is_migrated(self):
        for name in ("dcc.conf", "dcc.conf.pending"):
            self.put(name, LEGACY)
            self.ok()
            conf = self.read(name)
            self.assertEqual(os.stat(os.path.join(self.etc, name)).st_mode & 0o777, 0o640)
            self.assertNotIn("0f1e2d", conf)
            self.assertNotIn("3yZe7d", conf)
            self.assertIn(INCLUDE, conf)
            self.assertIn('api-key-hash = "abc"', conf)
            self.assertEqual(self.unsealed(), 'dcc.wallet {\n  password = "0f1e2d"\n  seed = "3yZe7d"\n}\n')
            self.assertEqual(sorted(f for f in os.listdir(self.etc) if not f.startswith("dcc.conf")), [])

    def test_running_again_changes_nothing(self):
        self.put("dcc.conf", LEGACY)
        self.ok()
        conf, sealed = self.read("dcc.conf"), self.unsealed()
        self.ok()
        self.assertEqual((self.read("dcc.conf"), self.unsealed()), (conf, sealed))

    def test_failed_encryption_loses_nothing(self):
        self.put("dcc.conf", LEGACY)
        self.assertNotEqual(self.seal(FAIL_SEAL="1").returncode, 0)
        self.assertEqual(self.read("dcc.conf"), LEGACY)
        self.assertFalse(os.path.exists(self.sealed))

    def test_unreadable_encrypted_copy_keeps_the_plain_one(self):
        self.put("dcc.conf", LEGACY)
        self.assertNotEqual(self.seal(BAD_SEAL="1").returncode, 0)
        self.assertEqual(self.read("dcc.conf"), LEGACY)
        self.assertTrue(os.path.exists(os.path.join(self.etc, "wallet.conf")))
        self.assertFalse(os.path.exists(self.sealed))

    def test_box_not_set_up_is_left_alone(self):
        self.ok()
        self.assertEqual(os.listdir(self.etc), [])


class Units(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(PKG, name)) as f:
            return f.read()

    def test_node_gets_the_secret_only_as_an_encrypted_credential(self):
        unit = self.read("decentralchain-node.service")
        for line in ("Requires=decentralos-wallet-seal.service", "After=decentralos-wallet-seal.service",
                     "LoadCredentialEncrypted=wallet.conf:/var/lib/decentralos/wallet.cred"):
            self.assertIn(line, unit)

    def test_seal_units_are_packaged_and_enabled(self):
        build = self.read("PKGBUILD")
        for name in ("decentralos-wallet-seal", "decentralos-wallet-seal.service", "decentralos-wallet-seal.path"):
            self.assertIn(f"'{name}'", build)
        self.assertIn("decentralos-wallet-seal.path", self.read("decentralchain-node.install"))


if __name__ == "__main__":
    unittest.main()
