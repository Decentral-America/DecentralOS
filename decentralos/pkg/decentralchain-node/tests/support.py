"""Shared fixtures: a fresh server.py per test with temporary directories, and a
real HTTP server whose client address can be set from the test."""

import importlib.util
import ipaddress
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

PKG = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PKG)

PIN = "482913"  # the owner secret tests set up a box with
GENESIS = {"mainnet": ("?", "3o8pGenesisMain"), "testnet": ("!", "5be1GenesisTest")}


def chain_conf(chain_id, genesis, peers='"seed.example:6868"'):
    return f'''dcc.network.known-peers = [{peers}]
dcc.blockchain.custom {{
  address-scheme-character = "{chain_id}"
  genesis {{
    signature = "{genesis}"
  }}
}}
'''


def load_server(root):
    os.environ.update(DCC_SHARE=os.path.join(root, "share"), DCC_CONF_DIR=os.path.join(root, "etc"),
                      DCC_DATA_DIR=os.path.join(root, "lib"))
    spec = importlib.util.spec_from_file_location("server_under_test", os.path.join(PKG, "server.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Base(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, True)
        for d in ("share/conf", "etc", "lib"):
            os.makedirs(os.path.join(self.root, d))
        shutil.copy(os.path.join(PKG, "seed-words.txt"), os.path.join(self.root, "share"))
        for name, ident in GENESIS.items():
            self.put(f"share/conf/{name}.conf", chain_conf(*ident))
        # As packaged: stagenet has a genesis block but no peers to sync from.
        self.put("share/conf/stagenet.conf", chain_conf("S", "4ombGenesisStage", peers=""))
        self.s = load_server(self.root)
        self.commands = []
        self.nmcli = {}  # substring of a command line -> its output
        self.net = {"ip": "192.168.1.20", "kind": "wired", "online": True}

        def run(*cmd, **kw):
            line = " ".join(cmd)
            self.commands.append(line)
            for key, value in self.nmcli.items():
                if key in line:
                    return value
            return "<svg>" + cmd[-1] + "</svg>" if cmd[0] == "qrencode" else ""

        def offline(*args, **kw):
            raise OSError("no node in tests")

        self.s.run = run
        self.s.network = lambda: dict(self.net)
        self.s.node = offline

    def put(self, path, text):
        full = os.path.join(self.root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as f:
            f.write(text)
        return full


class Web(Base):
    def setUp(self):
        super().setUp()

        class Handler(self.s.Handler):
            def peer(h):
                return ipaddress.ip_address(h.headers.get("X-Test-Peer", "127.0.0.1"))

            def local_ip(h):
                return h.headers.get("X-Test-Local", "127.0.0.1")

        self.handler = Handler
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.httpd.serve_forever, args=(0.02,), daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)

    def request(self, path, body=None, peer="127.0.0.1", local=None, cookie=None, csrf=True, raw=None, host=None):
        headers = {"X-Test-Peer": peer}
        if host:
            headers["Host"] = host
        headers["X-Test-Local"] = local or ("10.42.0.1" if peer.startswith("10.42.0.") else "127.0.0.1")
        if cookie:
            headers["Cookie"] = cookie
        data = raw if raw is not None else None if body is None else json.dumps(body).encode()
        if data is not None and csrf:
            headers["X-DecentralOS"] = "1"
        req = urllib.request.Request(f"http://127.0.0.1:{self.httpd.server_port}{path}", data=data, headers=headers)

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(*args):
                return None

        try:
            with urllib.request.build_opener(NoRedirect).open(req, timeout=10) as r:
                return r.status, r.headers, r.read().decode()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.headers, e.read().decode()

    def get(self, path, **kw):
        code, _, text = self.request(path, **kw)
        return code, json.loads(text or "{}")

    def post(self, path, body, **kw):
        code, _, text = self.request(path, body, **kw)
        return code, json.loads(text or "{}")

    def confirm_body(self, **extra):
        _, j = self.get("/api/setup/phrase")
        words = j["phrase"].split()
        return dict({"words": {str(p): words[p - 1] for p in j["confirm"]}, "pin": PIN}, **extra)

    def setup_box(self, **extra):
        code, j = self.post("/api/setup", self.confirm_body(**extra))
        self.assertEqual(code, 200, j)
