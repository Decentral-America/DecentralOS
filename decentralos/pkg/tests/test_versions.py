"""Package sources cannot change without a new package version (ECO-2488)."""

import os
import shutil
import subprocess
import tempfile
import unittest

PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
NODE = "decentralos/pkg/node"


class Repo(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        self.put(NODE + "/PKGBUILD", self.pkgbuild("1.0.0", 1))
        self.put(NODE + "/server.py", "one\n")
        for script in ("check-versions.sh", "source-paths.sh", "build-repo.sh"):
            shutil.copy(os.path.join(PKG, script), os.path.join(self.root, "decentralos/pkg", script))
        self.git("init", "-q", "-b", "base")
        self.commit()
        self.git("checkout", "-q", "-b", "change")

    def pkgbuild(self, ver, rel):
        return f"pkgname=node\npkgver={ver}\npkgrel={rel}\n"

    def put(self, path, text, mode=0o644):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)
        os.chmod(full, mode)

    def git(self, *args):
        subprocess.run(["git", "-C", self.root, "-c", "user.name=t", "-c", "user.email=t@t", "-c",
                        "commit.gpgsign=false", *args], check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "c", "--allow-empty")


class Check(Repo):
    def check(self):
        self.commit()
        return subprocess.run(["bash", "decentralos/pkg/check-versions.sh", "base"], cwd=self.root,
                              capture_output=True, text=True).returncode

    def test_changed_source_without_a_bump_fails(self):
        self.put(NODE + "/server.py", "two\n")
        self.assertEqual(self.check(), 1)

    def test_changed_source_with_a_higher_pkgrel_or_pkgver_passes(self):
        self.put(NODE + "/server.py", "two\n")
        for ver, rel in (("1.0.0", 2), ("1.0.1", 1), ("1.0.0", 10)):
            self.put(NODE + "/PKGBUILD", self.pkgbuild(ver, rel))
            self.assertEqual(self.check(), 0, (ver, rel))

    def test_lower_version_fails(self):
        self.put(NODE + "/PKGBUILD", self.pkgbuild("0.9.0", 5))
        self.assertEqual(self.check(), 1)

    def test_repository_key_is_part_of_the_package(self):
        self.put("decentralos/keys/decentralos.asc", "key\n")
        self.assertEqual(self.check(), 1)

    def test_tests_and_other_files_need_no_bump(self):
        self.put(NODE + "/tests/test_x.py", "x\n")
        self.put("decentralos/rebrand.sh", "x\n")
        self.assertEqual(self.check(), 0)

    def test_new_package_passes(self):
        self.put("decentralos/pkg/other/PKGBUILD", self.pkgbuild("1.0.0", 1))
        self.assertEqual(self.check(), 0)


class Publish(Repo):
    """build-repo.sh with the network, makepkg and signing stubbed out."""

    def setUp(self):
        super().setUp()
        self.published = os.path.join(self.root, "published")
        os.makedirs(self.published)
        self.put("decentralos/pkg/build-os-packages.sh", "#!/bin/bash\n", 0o755)
        self.put("decentralos/pkg/sign-repo.sh", "#!/bin/bash\n", 0o755)
        self.put("bin/curl", '#!/bin/bash\nsrc="$PUBLISHED/${!###*/}"\n'
                             '[[ $2 == "-o" ]] && exec cp "$PUBLISHED/${4##*/}" "$3"\nexec cat "$src"\n', 0o755)
        self.put("bin/makepkg", '#!/bin/bash\nif [[ $1 == --packagelist ]]; then echo /x/node.pkg.tar.zst\n'
                                'else echo built >"$PKGDEST/node.pkg.tar.zst"; fi\n', 0o755)
        self.put("bin/realpath", '#!/bin/bash\necho "${!#}"\n', 0o755)

    def build(self):
        self.commit()
        out = os.path.join(self.root, "out")
        shutil.rmtree(out, True)
        env = dict(os.environ, PATH=os.path.join(self.root, "bin") + os.pathsep + os.environ["PATH"],
                   PUBLISHED=self.published)
        r = subprocess.run(["bash", "decentralos/pkg/build-repo.sh", out], cwd=self.root, env=env,
                           capture_output=True, text=True)
        return r, out

    def publish(self):
        r, out = self.build()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        shutil.copytree(out, self.published, dirs_exist_ok=True)

    def test_unchanged_sources_reuse_the_published_package(self):
        self.publish()
        r, out = self.build()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Reusing published", r.stdout)
        self.assertTrue(os.path.exists(os.path.join(out, "node.pkg.tar.zst.sources")))

    def test_changed_sources_cannot_reuse_the_published_package(self):
        self.publish()
        self.put(NODE + "/server.py", "two\n")
        r, _ = self.build()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("raise pkgrel", r.stdout + r.stderr)

    def test_published_package_of_unknown_sources_is_not_reused(self):
        self.publish()
        os.remove(os.path.join(self.published, "node.pkg.tar.zst.sources"))
        self.assertNotEqual(self.build()[0].returncode, 0)


if __name__ == "__main__":
    unittest.main()
