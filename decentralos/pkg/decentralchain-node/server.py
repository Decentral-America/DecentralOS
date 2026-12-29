#!/usr/bin/python3
"""DecentralOS node dashboard.

A small local web app that is the whole owner experience: one-step node setup,
live status, plain-language alerts, staking and network help, and phone pairing.
The screen shows it full-screen as the kiosk; a phone reaches it over the LAN
after scanning the pairing QR code.

Runs as the unprivileged `decentralchain` user. It never needs root: it writes
the node's config, and a systemd path unit restarts the node when that changes.
"""

import getpass
import hashlib
import ipaddress
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.append(HERE)
import snapshot  # noqa: E402  (sits next to this file)

PORT = 6870
SHARE = os.environ.get("DCC_SHARE", "/usr/share/decentralchain")
CONF_DIR = os.environ.get("DCC_CONF_DIR", "/etc/decentralchain")
DATA_DIR = os.environ.get("DCC_DATA_DIR", "/var/lib/decentralchain")
CONF = os.path.join(CONF_DIR, "dcc.conf")
# The finished config while a snapshot is still being imported; the node starts once it is renamed to CONF.
PENDING_CONF = CONF + ".pending"
SNAPSHOT_ENV = os.path.join(CONF_DIR, "snapshot.env")
API_KEY_FILE = os.path.join(CONF_DIR, "api-key")
# The wallet password and seed, only until decentralos-wallet-seal has encrypted them.
SECRET_FILE = os.path.join(CONF_DIR, "wallet.conf")
SECRET_CREDENTIAL = "/run/credentials/decentralchain-node.service/wallet.conf"
TOKEN_FILE = os.path.join(DATA_DIR, "dashboard-token")
# The owner's PIN or password, hashed, and the count of wrong tries. It guards the recovery phrase.
OWNER_FILE = os.path.join(DATA_DIR, "owner-secret")
SECRET_LENGTH = range(6, 129)
FREE_TRIES = 5  # wrong entries before each further one has to wait
NODE_API = "http://127.0.0.1:6869"
IDLE_TIMEOUT = 30  # seconds a connection may stay silent before it is dropped
# The networks the owner can choose at setup. "api" is the public node used to show the wider network.
CHAINS = {
    "mainnet": {"label": "Mainnet", "api": "https://mainnet-node.decentralchain.io"},
    "testnet": {"label": "Testnet (test coins with no value)", "api": "https://testnet-node.decentralchain.io"},
    "stagenet": {"label": "Stagenet", "api": ""},
}
# A known-peers list with at least one entry, allowing comment lines before it.
HAS_PEERS = re.compile(r'known-peers\s*=\s*\[(?:\s|#[^\n]*\n)*"')
SERVICE = "decentralchain-node.service"
# First-time setup without a cable or keyboard: the box offers its own Wi-Fi
# network, the owner joins it from a phone and picks their home Wi-Fi there.
HOTSPOT = "decentralos-setup"
HOTSPOT_SSID = "DecentralOS-Setup"
HOTSPOT_KEY_FILE = os.path.join(DATA_DIR, "hotspot-key")  # this box's own Wi-Fi key
RETIRED_FILE = os.path.join(DATA_DIR, "hotspot-retired")  # set up and been on a network: no more hotspot
KEY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # nothing that is easy to misread on a label
HOTSPOT_IP = "10.42.0.1"
HOTSPOT_NET = ipaddress.ip_network("10.42.0.0/24")  # NetworkManager's shared-connection range
LOCAL_NAME = "decentralos.local"
STAKE_NEEDED = 1000  # DCC held or leased before a node may generate blocks
CONFIRM_WORDS = 4  # words the owner types back to prove the recovery phrase was written down
# The box is behind when it trails the public node by more than LAG_BLOCKS blocks
# on LAG_REFRESHES refreshes of the public network in a row (30 seconds apart).
LAG_BLOCKS = 10
LAG_REFRESHES = 2
UNIT = 10**8

B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def base58(data: bytes) -> str:
    n, out = int.from_bytes(data, "big"), ""
    while n:
        n, r = divmod(n, 58)
        out = B58[r] + out
    return "1" * (len(data) - len(data.lstrip(b"\0"))) + out


def unbase58(text: str) -> bytes:
    n = 0
    for c in text:
        n = n * 58 + B58.index(c)
    return n.to_bytes((n.bit_length() + 7) // 8, "big")


# Keccak-256 (the pre-standard SHA-3 the node uses); hashlib only has the final SHA-3.
_RC = [
    0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000,
    0x000000000000808B, 0x0000000080000001, 0x8000000080008081, 0x8000000000008009,
    0x000000000000008A, 0x0000000000000088, 0x0000000080008009, 0x000000008000000A,
    0x000000008000808B, 0x800000000000008B, 0x8000000000008089, 0x8000000000008003,
    0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
    0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008,
]
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]
_M = (1 << 64) - 1


def _rol(x, n):
    return ((x << n) | (x >> (64 - n))) & _M if n else x


def keccak256(data: bytes) -> bytes:
    rate = 136
    p = bytearray(data)
    p.append(0x01)
    p.extend(b"\0" * (-len(p) % rate))
    p[-1] |= 0x80
    a = [[0] * 5 for _ in range(5)]
    for off in range(0, len(p), rate):
        for i in range(rate // 8):
            a[i % 5][i // 5] ^= int.from_bytes(p[off + 8 * i : off + 8 * i + 8], "little")
        for rc in _RC:
            c = [a[x][0] ^ a[x][1] ^ a[x][2] ^ a[x][3] ^ a[x][4] for x in range(5)]
            d = [c[(x - 1) % 5] ^ _rol(c[(x + 1) % 5], 1) for x in range(5)]
            a = [[a[x][y] ^ d[x] for y in range(5)] for x in range(5)]
            b = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    b[y][(2 * x + 3 * y) % 5] = _rol(a[x][y], _ROT[x][y])
            a = [[b[x][y] ^ ((~b[(x + 1) % 5][y]) & b[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
            a[0][0] ^= rc
    return b"".join(a[i % 5][i // 5].to_bytes(8, "little") for i in range(4))


def secure_hash(data: bytes) -> bytes:
    return keccak256(hashlib.blake2b(data, digest_size=32).digest())


def run(*cmd, timeout=8):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def node(path, key=None, timeout=3, base=NODE_API):
    req = urllib.request.Request(base + path)
    if key:
        req.add_header("X-API-Key", key)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def write_private(path, text):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    os.fchmod(fd, 0o640)  # whatever the umask
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


def token():
    t = read(TOKEN_FILE)
    if not t:
        t = secrets.token_urlsafe(18)
        write_private(TOKEN_FILE, t)
    return t


_key_lock = threading.Lock()


def hotspot_key():
    """The setup network's WPA key, random for every box and made on first boot."""
    with _key_lock:
        key = read(HOTSPOT_KEY_FILE)
        if len(key) < 8:
            key = "".join(secrets.choice(KEY_ALPHABET) for _ in range(12))
            write_private(HOTSPOT_KEY_FILE, key + "\n")
        return key


def owner_hash(secret, salt):
    return hashlib.scrypt(secret.encode(), salt=salt, n=2**14, r=8, p=1)


def secret_problem(secret):
    if isinstance(secret, str) and len(secret) in SECRET_LENGTH:
        return ""
    return f"Choose a PIN or password of at least {SECRET_LENGTH.start} characters."


def set_owner_secret(secret):
    salt = secrets.token_bytes(16)
    write_private(OWNER_FILE, json.dumps({"salt": salt.hex(), "hash": owner_hash(secret, salt).hex(),
                                          "fails": 0, "until": 0}))


def check_owner_secret(secret):
    """(200, "") for the right secret, else the status and reason. Wrong tries are
    counted on disk, so restarting the box does not reset them. Callers serialise."""
    try:
        saved = json.loads(read(OWNER_FILE))
        salt, expected = bytes.fromhex(saved["salt"]), bytes.fromhex(saved["hash"])
    except (ValueError, KeyError):
        return 403, "No PIN or password is set yet. In a terminal on this box, run: decentralos-node pin"
    wait = saved["until"] - time.time()
    if wait > 0:
        return 429, f"Too many wrong tries. Try again in {int(wait // 60) + 1} minutes."
    if isinstance(secret, str) and secrets.compare_digest(owner_hash(secret, salt), expected):
        saved.update(fails=0, until=0)
        write_private(OWNER_FILE, json.dumps(saved))
        return 200, ""
    saved["fails"] += 1
    if saved["fails"] >= FREE_TRIES:  # one minute, doubling up to an hour
        saved["until"] = time.time() + min(3600, 60 * 2 ** min(saved["fails"] - FREE_TRIES, 6))
    write_private(OWNER_FILE, json.dumps(saved))
    return 403, "That PIN or password is not right."


def chain_conf(name):
    return os.path.join(SHARE, "conf", name + ".conf")


def chain_available(name):
    """Packaged, with a real genesis block and someone to sync from. Stagenet
    has not been launched: its packaged conf has an empty peer list."""
    text = read(chain_conf(name))
    return bool(text) and "GENERATE_WITH" not in text and bool(HAS_PEERS.search(text))


def selected_chain():
    found = re.search(r'conf/(\w+)\.conf"', read(CONF) or read(PENDING_CONF))
    return found.group(1) if found and found.group(1) in CHAINS else "mainnet"


def public_api():
    return CHAINS[selected_chain()]["api"]


def configured():
    return os.path.exists(CONF) or os.path.exists(PENDING_CONF)


def network():
    route = run("ip", "-4", "route", "get", "1.1.1.1")
    parts = route.split()
    ip = parts[parts.index("src") + 1] if "src" in parts else ""
    dev = parts[parts.index("dev") + 1] if "dev" in parts else ""
    kind = "wifi" if dev.startswith("wl") else "wired" if dev else "none"
    online = False
    if ip:
        try:
            socket.create_connection(("1.1.1.1", 443), timeout=2).close()
            online = True
        except OSError:
            pass
    return {"ip": ip, "kind": kind, "online": online}


_cache = {}


def cached(name, ttl, fn):
    hit = _cache.get(name)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    value = fn()
    _cache[name] = (time.time(), value)
    return value


TX_NAMES = {3: "Token created", 4: "Transfer", 5: "Token reissued", 6: "Token burned", 7: "Exchange trade",
            8: "Lease started", 9: "Lease cancelled", 10: "Alias created", 11: "Mass transfer", 12: "Data stored",
            13: "Script set", 14: "Sponsorship", 15: "Token script set", 16: "App call", 17: "Token updated"}
chain = {"online": False}


def refresh_chain():
    global chain
    name = selected_chain()
    base = CHAINS[name]["api"]
    previous = chain if chain.get("network") == name else {"online": False, "network": name}

    def pub(path):
        return node(path, timeout=10, base=base)

    try:
        if not base:
            raise ValueError("this network has no public node")
        height = pub("/blocks/height")["height"]
        headers = pub(f"/blocks/headers/seq/{max(1, height - 99)}/{height}")
        txs = []
        for h in [b["height"] for b in reversed(headers) if b["transactionCount"]][:5]:
            for t in pub(f"/blocks/at/{h}")["transactions"][-10:]:
                amount = t.get("amount")
                txs.append({
                    "name": TX_NAMES.get(t.get("type"), "Transaction"), "id": t.get("id", ""),
                    "sender": t.get("sender", ""), "recipient": t.get("recipient", ""),
                    "amount": amount / UNIT if isinstance(amount, int) and not t.get("assetId") else None,
                    "time": t.get("timestamp", 0) // 1000, "height": h,
                })
        span = (headers[-1]["timestamp"] - headers[0]["timestamp"]) / 1000
        chain = {
            "online": True, "network": name, "height": height, "last_block": headers[-1]["timestamp"] // 1000,
            "block_seconds": round(span / max(1, len(headers) - 1)),
            "scanned": len(headers),
            "blocks": [{"height": b["height"], "time": b["timestamp"] // 1000, "txs": b["transactionCount"],
                        "generator": b["generator"]} for b in reversed(headers[-6:])],
            "txs": sorted(txs, key=lambda t: -t["time"])[:10],
        }
    except Exception:
        chain = dict(previous, online=False)


lag_refreshes = 0  # public network refreshes in a row that found this node behind


def block_lag(view, height):
    """Blocks the public node is ahead of this one. None when that is unknown: the
    last height is kept when the public node stops answering, so it is not used."""
    if not view.get("online") or view.get("network") != selected_chain():
        return None
    return max(0, view["height"] - height)  # this node can be ahead of a 30 second old view


def track_lag():
    global lag_refreshes
    try:
        lag = block_lag(chain, node("/node/status")["blockchainHeight"])
    except Exception:
        lag = None
    lag_refreshes = lag_refreshes + 1 if lag is not None and lag > LAG_BLOCKS else 0


def watch_chain():
    """Keep a picture of the public network, so the dashboard has something true
    to show while this node is still syncing, starting or stopped."""
    while True:
        refresh_chain()
        track_lag()
        name = selected_chain()
        for _ in range(15):  # every 30 seconds, sooner if the owner has just chosen another network
            time.sleep(2)
            if selected_chain() != name:
                break


wifi_seen = []   # networks found before the hotspot took over the radio
wifi_error = ""


def scan_wifi():
    seen, nets = set(), []
    for line in run("nmcli", "-t", "-f", "SSID,SIGNAL,SECURITY", "device", "wifi", "list", "--rescan", "yes", timeout=25).splitlines():
        ssid, _, signal = line.rpartition(":")[0].rpartition(":")
        ssid = ssid.replace("\\:", ":")
        if ssid and ssid != HOTSPOT_SSID and ssid not in seen:
            seen.add(ssid)
            nets.append({"ssid": ssid, "signal": int(signal or 0)})
    return sorted(nets, key=lambda n: -n["signal"])[:15]


def wifi_device():
    for line in run("nmcli", "-t", "-f", "DEVICE,TYPE", "device").splitlines():
        dev, _, kind = line.partition(":")
        if kind == "wifi":
            return dev
    return ""


def hotspot_active():
    return HOTSPOT in run("nmcli", "-t", "-f", "NAME", "connection", "show", "--active").splitlines()


def knows_a_wifi():
    lines = run("nmcli", "-t", "-f", "NAME,TYPE", "connection", "show").splitlines()
    return any(l.endswith(":802-11-wireless") and not l.startswith(HOTSPOT + ":") for l in lines)


def drop_hotspot():
    """Switch the setup network off and forget it, so no old key is ever reused."""
    if hotspot_active():
        run("nmcli", "connection", "down", HOTSPOT)
    if HOTSPOT in run("nmcli", "-t", "-f", "NAME", "connection", "show").splitlines():
        run("nmcli", "connection", "delete", "id", HOTSPOT)
    _cache.pop("hotspot", None)


joining = False  # the radio is busy joining the owner's Wi-Fi


def hotspot_tick():
    """Offer the setup hotspot only while the box has never been given a network:
    no cable and no saved Wi-Fi. Once it is on a network the hotspot goes away,
    and after setup it stays away."""
    global wifi_seen
    if joining:
        return
    if network()["kind"] != "none":
        drop_hotspot()
        if os.path.exists(CONF) and not os.path.exists(RETIRED_FILE):
            write_private(RETIRED_FILE, "")
    elif not hotspot_active() and not knows_a_wifi() and not (os.path.exists(CONF) and os.path.exists(RETIRED_FILE)):
        dev = wifi_device()
        if dev:
            wifi_seen = scan_wifi() or wifi_seen
            drop_hotspot()
            run("nmcli", "device", "wifi", "hotspot", "ifname", dev, "con-name", HOTSPOT,
                "ssid", HOTSPOT_SSID, "password", hotspot_key(), timeout=30)
            run("nmcli", "connection", "modify", HOTSPOT, "connection.autoconnect", "no")
            _cache.pop("hotspot", None)


def manage_hotspot():
    try:
        drop_hotspot()  # a profile left by an earlier version may carry its old shared password
    except Exception:
        pass
    time.sleep(25)  # let a cable or a known Wi-Fi come up first
    while True:
        try:
            hotspot_tick()
        except Exception:
            pass
        time.sleep(20)


def join_wifi(ssid, password):
    global wifi_error, joining
    wifi_error = ""
    joining = True
    try:
        known = ssid in run("nmcli", "-t", "-f", "NAME", "connection", "show").splitlines()
        time.sleep(2)  # let the reply reach a phone on the hotspot before the hotspot goes away
        run("nmcli", "connection", "down", HOTSPOT)
        cmd = ["nmcli", "device", "wifi", "connect", ssid] + (["password", password] if password else [])
        ok = False
        for _ in range(2):
            run("nmcli", "device", "wifi", "rescan")
            time.sleep(5)
            try:
                ok = subprocess.run(cmd, capture_output=True, timeout=60).returncode == 0
            except (OSError, subprocess.SubprocessError):
                ok = False
            if ok:
                break
        _cache.pop("net", None)
        if ok:
            drop_hotspot()
        else:
            if not known:  # forget what this attempt added, so the setup hotspot comes back
                run("nmcli", "connection", "delete", "id", ssid)
            wifi_error = f"Could not join \u201c{ssid}\u201d. Check the password and try again."
    finally:
        joining = False


def publish_name():
    """Answer to decentralos.local on the home network, so a phone can find the
    box again after it moves from the setup hotspot to the home Wi-Fi."""
    proc, current = None, ""
    while True:
        ip = cached("net", 10, network)["ip"]
        if ip != current or (proc and proc.poll() is not None):
            if proc:
                proc.terminate()
            proc, current = None, ip
            if ip:
                try:
                    proc = subprocess.Popen(["avahi-publish", "-a", "-R", LOCAL_NAME, ip],
                                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                except OSError:
                    pass
        time.sleep(15)


class Portal(BaseHTTPRequestHandler):
    """Port 80 on the setup hotspot: whatever page a phone asks for, send it to the dashboard.
    That is what makes phones pop the dashboard open by themselves after joining."""

    timeout = IDLE_TIMEOUT

    def do_GET(self):
        self.send_response(302)
        self.send_header("Location", f"http://{HOTSPOT_IP}:{PORT}/")
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_HEAD = do_POST = do_GET

    def log_message(self, *args):
        pass


def word_list():
    with open(os.path.join(SHARE, "seed-words.txt")) as f:
        return f.read().split()


def new_phrase():
    words = word_list()
    return " ".join(secrets.choice(words) for _ in range(15))


def check_restore(text):
    """An existing recovery phrase, tidied up, or the reason it cannot be right."""
    words = text.lower().split() if isinstance(text, str) else []
    if len(words) != 15:
        return "", f"A recovery phrase has 15 words; you entered {len(words)}."
    known = set(word_list())
    for i, word in enumerate(words, 1):
        if word not in known:
            return "", f"Word {i} (\u201c{word}\u201d) is not a recovery word. Check the spelling."
    return " ".join(words), ""


def backup_confirmed(phrase, positions, given):
    if not isinstance(given, dict):
        return False
    words = phrase.split()
    return all(str(given.get(str(p), "")).strip().lower() == words[p - 1] for p in positions)


snapshot_progress = 0
snapshot_error = ""


def snapshot_settings():
    return snapshot.load_env(SNAPSHOT_ENV)


def snapshot_url(name):
    return snapshot_settings().get("SNAPSHOT_URL_" + name.upper(), "")


def public_node(name):
    base = CHAINS[name]["api"]
    return (lambda path: node(path, timeout=10, base=base)) if base else None


def finish_setup():
    """Import the chain snapshot, then hand the config to the node. Whatever goes
    wrong with the snapshot, the node still starts and syncs from the first block."""
    global snapshot_error, snapshot_progress
    name, env = selected_chain(), snapshot_settings()
    snapshot_error, snapshot_progress = "", 0

    def progress(percent):
        global snapshot_progress
        snapshot_progress = percent

    try:
        if snapshot_url(name) and not snapshot.has_chain_data(DATA_DIR):
            snapshot.bootstrap(snapshot_url(name), DATA_DIR, name, chain_conf(name),
                               keyring=env.get("SNAPSHOT_KEYRING", ""),
                               allow_unsigned=env.get("SNAPSHOT_ALLOW_UNSIGNED", "").lower() == "yes",
                               public=public_node(name), progress=progress)
    except Exception as e:
        snapshot_error = str(e) or e.__class__.__name__
        print("snapshot import failed:", snapshot_error, file=sys.stderr, flush=True)
    os.replace(PENDING_CONF, CONF)


def start_finish():
    threading.Thread(target=finish_setup, daemon=True).start()


def provision(phrase, name):
    """Write the node's config. The path unit sees the new file and starts the node."""
    api_key = secrets.token_hex(24)
    node_name = "DecentralOS-" + secrets.token_hex(2)
    conf = f"""# Written by the DecentralOS dashboard.
# The chain itself (genesis, peers, protocol settings) comes from the packaged file.
include file("{SHARE}/conf/{name}.conf")

# The wallet password and seed, decrypted into memory for the node alone.
include required(file("{SECRET_CREDENTIAL}"))

dcc {{
  network.node-name = "{node_name}"

  rest-api {{
    enable = yes
    bind-address = "127.0.0.1"
    port = 6869
    api-key-hash = "{base58(secure_hash(api_key.encode()))}"
  }}

  miner.enable = yes
}}
"""
    try:
        os.remove(os.path.join(DATA_DIR, "wallet", "wallet.dat"))
    except OSError:
        pass
    write_private(API_KEY_FILE, api_key + "\n")
    write_private(SECRET_FILE, f'''dcc.wallet {{
  password = "{secrets.token_hex(24)}"
  seed = "{base58(phrase.encode())}"
}}
''')
    if snapshot_url(name) and not snapshot.has_chain_data(DATA_DIR):
        write_private(PENDING_CONF, conf)
        start_finish()
    else:
        write_private(CONF, conf)


def alerts(s):
    out = []

    def add(level, title, fix):
        out.append({"level": level, "title": title, "fix": fix})

    net = s["net"]
    if net["kind"] == "none" and s.get("hotspot"):
        key = f"\u201c{s['hotspot_key']}\u201d" if s.get("hotspot_key") else "printed on the box"
        add("warn", "This box is waiting to be connected",
            f"On your phone, join the Wi-Fi network \u201c{HOTSPOT_SSID}\u201d with the password {key}, "
            "then choose your home Wi-Fi. Or plug a cable from your router into the box.")
    elif net["kind"] == "none":
        add("bad", "This box is not connected to a network",
            "Plug an Ethernet cable from your router into the box, or join Wi-Fi from the Network section below.")
    elif not net["online"]:
        add("bad", "No internet connection",
            "The box is on your network but cannot reach the internet. Check that your router is online, then wait a minute.")
    if s["state"] == "offline":
        add("bad", "Your node has stopped",
            "It normally restarts by itself within a minute. If this message stays, unplug the box, wait ten seconds and plug it back in.")
    if s["state"] in ("syncing", "synced") and s["peers"] == 0 and net["online"]:
        add("warn", "Not connected to any other nodes yet",
            "This is normal for the first few minutes. If it lasts longer than half an hour, restart your router.")
    # The current lag is checked too, so the warning clears as soon as the node has caught up.
    if s["lag"] is not None and s["lag"] > LAG_BLOCKS and lag_refreshes >= LAG_REFRESHES:
        add("warn", "Your node is behind the network",
            f"It is {s['lag']:,} blocks behind. If it is still catching up, leave the box on. "
            "If it was up to date before, restart your router.")
    if s["state"] == "syncing":
        add("info", "Catching up with the network",
            "Your node is downloading the blockchain. This can take many hours the first time. Leave the box on; nothing else is needed.")
    if s["disk"]["free_gb"] < 10:
        add("bad", "Storage is almost full",
            f"Only {s['disk']['free_gb']} GB is left. Contact support before the node runs out of room.")
    if s.get("snapshot_error"):
        add("info", "Could not use the ready-made copy of the blockchain",
            f"Your node is downloading it from the first block instead, which takes longer. Nothing to do. ({s['snapshot_error']})")
    if s["state"] == "synced" and s["generating"] < STAKE_NEEDED:
        add("info", "Not earning rewards yet",
            f"Your node needs {STAKE_NEEDED:,} DCC held or leased to it. Follow the steps under Earning rewards below.")
    return out


def forging(address, details, state):
    """Where the owner is on the way to creating blocks, and who has leased to this node."""
    effective, generating = details["effective"] / UNIT, details["generating"] / UNIT
    try:
        leases = [{"id": l["id"], "sender": l["sender"], "amount": l["amount"] / UNIT, "height": l.get("height", 0)}
                  for l in node("/leasing/active/" + address)
                  if l.get("recipient") == address and l.get("sender") != address and l.get("status", "active") == "active"]
        leases.sort(key=lambda l: -l["amount"])
    except Exception:
        leases = None  # unknown, which is not the same as none
    if state != "synced":
        stage = "sync"
    elif generating >= STAKE_NEEDED:
        stage = "forging"
    elif effective >= STAKE_NEEDED:
        stage = "maturing"
    else:
        stage = "fund"
    return {"stage": stage, "effective": effective, "missing": max(0, STAKE_NEEDED - effective),
            "leased_in": sum(l["amount"] for l in leases or []), "leases": leases}


def status(local=False):
    s = {
        "configured": configured(), "state": "unconfigured", "height": 0, "peers": 0, "lag": None,
        "behind": 0, "progress": 0, "address": "", "balance": 0, "generating": 0,
        "needed": STAKE_NEEDED, "version": "", "forging": None,
    }
    s["network"] = selected_chain()
    s["networks"] = [{"name": n, "label": c["label"], "available": chain_available(n)} for n, c in CHAINS.items()]
    s["net"] = cached("net", 10, network)
    s["hotspot"] = cached("hotspot", 5, hotspot_active)
    s["hotspot_ssid"] = HOTSPOT_SSID
    if local:  # the key is for the box's own screen and the label, nobody else
        s["hotspot_key"] = hotspot_key()
    s["wifi_error"] = wifi_error
    s["snapshot_error"] = snapshot_error
    usage = shutil.disk_usage(DATA_DIR if os.path.isdir(DATA_DIR) else "/")
    s["disk"] = {"free_gb": usage.free // 2**30, "total_gb": usage.total // 2**30}
    view = chain if chain.get("network") == s["network"] else {"online": False}
    if os.path.exists(PENDING_CONF) and not os.path.exists(CONF):
        s["state"], s["progress"] = "importing", snapshot_progress
    elif s["configured"]:
        try:
            s["height"] = node("/node/status")["blockchainHeight"]
            s["peers"] = len(node("/peers/connected")["peers"])
            last = node("/blocks/headers/last")["timestamp"] / 1000
            first = cached("genesis", 86400, lambda: node("/blocks/headers/at/1")["timestamp"] / 1000)
            now = time.time()
            s["behind"] = max(0, int(now - last))
            if view.get("height"):  # blocks done out of the network's total is the truest measure
                s["progress"] = round(min(100, 100 * s["height"] / view["height"]), 1)
            else:
                s["progress"] = round(min(100, 100 * (last - first) / max(1, now - first)), 1)
            s["state"] = "synced" if s["behind"] < 180 else "syncing"
            s["version"] = cached("version", 3600, lambda: node("/node/version")["version"])
            addresses = node("/addresses")
            if addresses:
                s["address"] = addresses[0]
                bal = node("/addresses/balance/details/" + addresses[0])
                s["balance"] = bal["regular"] / UNIT
                s["generating"] = bal["generating"] / UNIT
                s["forging"] = forging(addresses[0], bal, s["state"])
        except Exception:
            active = run("systemctl", "is-active", SERVICE) in ("active", "activating")
            fresh = time.time() - os.path.getmtime(CONF) < 300
            s["state"] = "starting" if active or fresh else "offline"
    if s["state"] in ("synced", "syncing"):  # only a node that answered has a height to compare
        s["lag"] = block_lag(view, s["height"])
    s["chain"] = view
    s["alerts"] = alerts(s)
    return s


def guest_status():
    """All an unpaired phone on the setup hotspot may learn about a box that is already set up."""
    return {"guest": True, "configured": True, "local": False, "near": True, "net": cached("net", 10, network),
            "wifi_error": wifi_error, "home_link": f"http://{LOCAL_NAME}:{PORT}/"}


def qr_svg(text):
    return run("qrencode", "-t", "SVG", "-m", "2", "-o", "-", text)


class Handler(BaseHTTPRequestHandler):
    server_version = "DecentralOS"
    timeout = IDLE_TIMEOUT
    pending_phrase = None
    pending_positions = ()
    lock = threading.Lock()

    def log_message(self, *args):
        pass

    def peer(self):
        return ipaddress.ip_address(self.client_address[0])

    def local_ip(self):
        return self.connection.getsockname()[0]

    def local(self):
        return self.peer().is_loopback

    def known_host(self):
        """Whether the browser asked for this box by one of its own names. A web page
        can point its own name at the box (DNS rebinding); opened on the box's screen
        it would otherwise count as the owner."""
        hosts = self.headers.get_all("Host", [])
        if len(hosts) != 1:
            return False
        host = hosts[0].strip().lower().removesuffix(f":{self.server.server_port}")
        return host in ("127.0.0.1", "localhost", LOCAL_NAME, self.local_ip())

    def on_hotspot(self):
        """Really a client of the setup hotspot. The address alone proves nothing:
        a home network may use the same range."""
        return (self.peer() in HOTSPOT_NET and self.local_ip() == HOTSPOT_IP
                and cached("hotspot", 5, hotspot_active))

    def near(self):
        """On the box's own screen, or a phone on the setup hotspot: allowed to change the network."""
        return self.local() or self.on_hotspot()

    def paired(self, query):
        """Loopback is the kiosk. Anything else must be on the LAN and hold the pairing token."""
        if self.local():
            return True
        if not self.peer().is_private:
            return False
        cookie = self.headers.get("Cookie", "")
        given = query.get("t", [""])[0] or next(
            (c.split("=", 1)[1] for c in cookie.replace(" ", "").split(";") if c.startswith("dos=")), "")
        return bool(given) and secrets.compare_digest(given.encode(), token().encode())

    def role(self, query):
        """"owner" may use the dashboard. Knowing the hotspot key makes a phone the
        owner of a box nobody has set up yet; on a set-up box it only makes it a
        "guest", who can put the box on Wi-Fi and nothing else."""
        if self.paired(query):
            return "owner"
        if self.on_hotspot():
            return "guest" if configured() else "owner"
        return ""

    def send(self, code, body, ctype="application/json", headers=()):
        data = body if isinstance(body, bytes) else body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        # Another site must not put the dashboard in a frame and steer the owner's clicks.
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def json(self, obj, code=200, headers=()):
        self.send(code, json.dumps(obj), headers=headers)

    def refuse(self):
        self.send(403, "<h2>Scan the QR code on your DecentralOS screen to connect this device.</h2>", "text/html")

    def pairing_cookie(self):
        return ("Set-Cookie", f"dos={token()}; Max-Age=31536000; HttpOnly; SameSite=Strict; Path=/")

    def do_GET(self):
        if not self.known_host():
            return self.send(403, "<h2>Open the dashboard at decentralos.local or the box's address.</h2>", "text/html")
        url = urlparse(self.path)
        query = parse_qs(url.query)
        role = self.role(query)
        if not role or (role == "guest" and url.path not in ("/", "/api/status", "/api/wifi")):
            return self.refuse()
        if url.path == "/":
            if "t" in query and self.paired(query):  # first visit from the QR code: keep the token in a cookie, drop it from the URL
                return self.send(302, "", headers=[self.pairing_cookie(), ("Location", "/")])
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                return self.send(200, f.read(), "text/html; charset=utf-8")
        if url.path == "/api/status":
            if role == "guest":
                return self.json(guest_status())
            s = status(local=self.local())
            s["local"] = self.local()
            s["near"] = self.near()
            s["home_link"] = f"http://{LOCAL_NAME}:{PORT}/?t={token()}"
            return self.json(s)
        if url.path == "/api/qr":
            kind = query.get("kind", [""])[0]
            if kind in ("hotspot", "pair") and not self.local():  # these carry secrets
                return self.refuse()
            if kind == "hotspot":
                text = f"WIFI:T:WPA;S:{HOTSPOT_SSID};P:{hotspot_key()};;"
            elif kind == "pair":
                ip = cached("net", 10, network)["ip"]
                text = f"http://{ip}:{PORT}/?t={token()}" if ip else ""
            else:
                text = status()["address"]
            return self.send(200, qr_svg(text) if text else "<svg xmlns='http://www.w3.org/2000/svg'/>", "image/svg+xml")
        if url.path == "/api/setup/phrase":
            if configured():
                return self.json({"error": "already set up"}, 409)
            with self.lock:
                if not Handler.pending_phrase:
                    Handler.pending_phrase = new_phrase()
                    Handler.pending_positions = sorted(secrets.SystemRandom().sample(range(1, 16), CONFIRM_WORDS))
                return self.json({"phrase": Handler.pending_phrase, "confirm": Handler.pending_positions})
        if url.path == "/api/wifi":
            if not self.near():
                return self.json({"error": "local only"}, 403)
            # The radio cannot search while it is busy being the hotspot.
            return self.json({"networks": wifi_seen if hotspot_active() else scan_wifi()})
        self.send(404, "{}")

    def do_POST(self):
        if not self.known_host():
            return self.json({"error": "forbidden"}, 403)
        url = urlparse(self.path)
        role = self.role({})
        # A custom header cannot be sent cross-site without a preflight we never grant,
        # so another web page cannot drive these endpoints from the owner's browser.
        if not role or self.headers.get("X-DecentralOS") != "1" or (role == "guest" and url.path != "/api/wifi"):
            return self.json({"error": "forbidden"}, 403)
        try:
            body = json.loads(self.rfile.read(max(0, min(int(self.headers.get("Content-Length") or 0), 65536))) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self.json({"error": "bad request"}, 400)
        if url.path == "/api/setup":
            return self.do_setup(body)
        if url.path == "/api/seed":
            return self.do_seed(body)
        if url.path == "/api/wifi":
            if not self.near():
                return self.json({"error": "local only"}, 403)
            ssid, password = str(body.get("ssid") or "").strip(), str(body.get("password") or "")
            if not ssid:
                return self.json({"error": "Choose a Wi-Fi network first."}, 400)
            threading.Thread(target=join_wifi, args=(ssid, password), daemon=True).start()
            return self.json({"ok": True})
        self.send(404, "{}")

    def do_seed(self, body):
        """The recovery phrase: on the box's own screen, and only to someone who knows the owner's secret."""
        if not self.local():
            return self.json({"error": "The recovery phrase can only be shown on the box's own screen."}, 403)
        with self.lock:
            code, problem = check_owner_secret(body.get("pin"))
        if problem:
            return self.json({"error": problem}, code)
        try:
            seed = node("/wallet/seed", key=read(API_KEY_FILE))["seed"]
            return self.json({"phrase": unbase58(seed).decode(errors="replace")})
        except Exception:
            return self.json({"error": "The node is not running yet. Try again in a minute."}, 503)

    def do_setup(self, body):
        """A new wallet needs words of its phrase typed back; a restored one needs a well-formed phrase."""
        with self.lock:
            if configured():
                return self.json({"error": "already set up"}, 409)
            name = body.get("network") or "mainnet"
            if not isinstance(name, str) or name not in CHAINS or not chain_available(name):
                return self.json({"error": "That network is not available."}, 400)
            if "phrase" in body:
                phrase, problem = check_restore(body["phrase"])
                if not problem and phrase == Handler.pending_phrase:
                    problem = "That is the new phrase shown here. Confirm it with the new-wallet steps instead."
                if problem:
                    return self.json({"error": problem}, 400)
            else:
                phrase = Handler.pending_phrase
                if not phrase:
                    return self.json({"error": "The recovery words have changed. Write down the words now shown."}, 409)
                if not backup_confirmed(phrase, Handler.pending_positions, body.get("words")):
                    return self.json({"error": "Those words do not match. Check your paper copy and try again."}, 400)
            if secret_problem(body.get("pin")):
                return self.json({"error": secret_problem(body.get("pin"))}, 400)
            headers = [self.pairing_cookie()] if self.on_hotspot() else []  # stays the owner once set up
            set_owner_secret(body["pin"])
            provision(phrase, name)
            Handler.pending_phrase = None
        return self.json({"ok": True}, headers=headers)


def set_pin_command():
    """`decentralos-node pin`: for a box set up before there was a PIN, or a forgotten one."""
    ask = getpass.getpass if sys.stdin.isatty() else lambda prompt: sys.stdin.readline().rstrip("\n")
    first, second = ask("New PIN or password: "), ask("Type it again: ")
    problem = secret_problem(first) or ("" if first == second else "The two entries differ.")
    if problem:
        sys.exit(problem)
    set_owner_secret(first)
    print("Saved.")


if __name__ == "__main__":
    if sys.argv[1:] == ["set-pin"]:
        set_pin_command()
        sys.exit(0)
    if len(sys.argv) > 1 and sys.argv[1] == "selftest":
        assert keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
        assert base58(b"hello world") == "StV1DL6CwTryKyV" and unbase58("StV1DL6CwTryKyV") == b"hello world"
        print(base58(secure_hash(sys.argv[2].encode())) if len(sys.argv) > 2 else "ok")
        sys.exit(0)
    hotspot_key()  # first boot: make this box's key before anyone needs it
    if os.path.exists(CONF) and os.path.exists(PENDING_CONF):
        os.remove(PENDING_CONF)
    elif os.path.exists(PENDING_CONF):
        start_finish()  # the box lost power while importing
    for job in (watch_chain, manage_hotspot, publish_name):
        threading.Thread(target=job, daemon=True).start()
    try:
        portal = ThreadingHTTPServer(("0.0.0.0", 80), Portal)
        threading.Thread(target=portal.serve_forever, daemon=True).start()
    except OSError:
        pass  # no permission for port 80: phones just need the address typed in
    ThreadingHTTPServer.address_family = socket.AF_INET
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
