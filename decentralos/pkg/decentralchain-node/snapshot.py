#!/usr/bin/python3
"""Chain snapshots: publish a copy of a node's blockchain, and import one on a new box.

A snapshot is the node's `data` directory only (never the wallet, config or
keys) plus manifest.json, which records the network, a block the snapshot
contains and the archive's sha256, optionally signed with gpg.

Usage: snapshot.py publish --network testnet --out DIR [--gpg-key ID]
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.parse
import urllib.request

CHAIN_IDS = {"mainnet": "?", "testnet": "!", "stagenet": "S"}
MANIFEST = "manifest.json"
SIGNATURE = MANIFEST + ".asc"
SOLID_DEPTH = 10  # the newest blocks can still change, and may not be on disk yet
SPARE_BYTES = 2**30  # left free after an import
SECRET = re.compile(r"(^wallet|\.conf$|^api-key|token|hotspot-key|\.env$)", re.I)
SKIP = re.compile(r"^(LOCK|LOG|LOG\.old.*)$")  # RocksDB's lock and its text logs


class SnapshotError(Exception):
    pass


def load_env(path):
    """KEY=VALUE lines; anything else is ignored."""
    out = {}
    try:
        with open(path) as f:
            for line in f:
                key, sep, value = line.strip().partition("=")
                if sep and not key.startswith("#"):
                    out[key.strip()] = value.strip().strip('"')
    except OSError:
        pass
    return out


def chain_identity(conf_path):
    """The chain id and genesis signature a packaged network config describes."""
    with open(conf_path) as f:
        text = f.read()
    chain_id = re.search(r'address-scheme-character\s*=\s*"(.)"', text)
    genesis = re.search(r'^\s*signature\s*=\s*"([^"]+)"', text, re.M)
    if not chain_id or not genesis:
        raise SnapshotError("the network config names no chain id or genesis block")
    return chain_id.group(1), genesis.group(1)


def has_chain_data(data_dir):
    try:
        return bool(os.listdir(os.path.join(data_dir, "data")))
    except FileNotFoundError:
        return False


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


# Publishing

def chain_files(data):
    """Every file to pack, refusing anything that has no business in a public archive."""
    files = []
    for root, dirs, names in os.walk(data):
        dirs.sort()
        for name in sorted(dirs + names):
            path = os.path.join(root, name)
            if SECRET.search(name):
                raise SnapshotError(f"refusing to publish: {path} looks like a secret or a config file")
            if os.path.islink(path) or not (os.path.isdir(path) or os.path.isfile(path)):
                raise SnapshotError(f"refusing to publish: {path} is not a plain file or directory")
            if name in names and not SKIP.match(name):
                files.append(path)
    if not files:
        raise SnapshotError(f"{data} holds no chain data")
    return files


def publish(data_dir, out_dir, network, api, stop, start, gpg_key=""):
    """Stop the node, pack its chain data, describe it, and start the node again."""
    data = os.path.join(data_dir, "data")
    if os.path.realpath(out_dir).startswith(os.path.realpath(data) + os.sep):
        raise SnapshotError("the output directory cannot be inside the chain data")
    genesis = api("/blocks/headers/at/1")
    height = api("/blocks/headers/last")["height"] - SOLID_DEPTH
    if height < 2:
        raise SnapshotError("the node has too few blocks to publish")
    block = api(f"/blocks/headers/at/{height}")
    manifest = {
        "format": 1, "network": network, "chain_id": CHAIN_IDS[network],
        "genesis": genesis.get("signature") or genesis["id"], "height": height,
        "block_id": block.get("id") or block["signature"], "state_hash": block.get("stateHash", ""),
        "node_version": api("/node/version")["version"], "created": int(time.time()),
        "archive": f"dcc-{network}-{height}.tar.gz",
    }
    os.makedirs(out_dir, exist_ok=True)
    archive = os.path.join(out_dir, manifest["archive"])
    try:
        stop()
        files = chain_files(data)
        manifest["data_size"] = sum(os.path.getsize(f) for f in files)
        with tarfile.open(archive + ".tmp", "w:gz", compresslevel=1) as tar:
            for path in files:
                tar.add(path, arcname=os.path.relpath(path, data_dir), recursive=False)
        os.replace(archive + ".tmp", archive)
    finally:
        start()
        if os.path.exists(archive + ".tmp"):
            os.remove(archive + ".tmp")
    manifest["size"] = os.path.getsize(archive)
    manifest["sha256"] = sha256_file(archive)
    path = os.path.join(out_dir, MANIFEST)
    with open(path + ".tmp", "w") as f:
        json.dump(manifest, f, indent=2)
    signature = os.path.join(out_dir, SIGNATURE)
    if os.path.exists(signature):
        os.remove(signature)
    if gpg_key:
        subprocess.run(["gpg", "--batch", "--yes", "--local-user", gpg_key, "--armor",
                        "--detach-sign", "--output", signature, path + ".tmp"], check=True)
    os.replace(path + ".tmp", path)
    return manifest


# Importing

def fetch(url, limit):
    with urllib.request.urlopen(url, timeout=30) as r:
        data = r.read(limit + 1)
    if len(data) > limit:
        raise SnapshotError(f"{url} is larger than expected")
    return data


def verify_signature(manifest_path, signature_path, keyring):
    try:
        ok = subprocess.run(["gpgv", "--keyring", os.path.abspath(keyring), signature_path, manifest_path],
                            capture_output=True, timeout=60).returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        raise SnapshotError("the manifest signature is not valid")


def download(url, path, size, sha256, progress):
    digest, done = hashlib.sha256(), 0
    with urllib.request.urlopen(url, timeout=60) as r, open(path, "wb") as f:
        for block in iter(lambda: r.read(1 << 20), b""):
            done += len(block)
            if done > size:
                break
            digest.update(block)
            f.write(block)
            progress(round(100 * done / size, 1))
    if done != size or digest.hexdigest() != sha256:
        raise SnapshotError("the download does not match the manifest checksum")


def extract(archive, dest, data_size):
    """Unpack plain files and directories under data/, and nothing else."""
    total = 0
    with tarfile.open(archive, "r|gz") as tar:
        for member in tar:
            parts = member.name.rstrip("/").split("/")
            total += member.size
            if (parts[0] != "data" or any(p in ("", ".", "..") for p in parts)
                    or not (member.isreg() or member.isdir()) or total > data_size):
                raise SnapshotError(f"unsafe entry in the archive: {member.name!r}")
            target = os.path.join(dest, *parts)
            if member.isdir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with tar.extractfile(member) as src, open(target, "xb") as out:
                shutil.copyfileobj(src, out, 1 << 20)


def bootstrap(url, data_dir, network, conf_path, keyring="", allow_unsigned=False, public=None,
              progress=lambda percent: None):
    """Download, verify and unpack a snapshot into data_dir/data. Returns its height.

    With a keyring the manifest must carry a valid signature. Without one the
    import is refused unless unsigned snapshots were explicitly allowed.
    `public` reads the public node's API, to refuse a snapshot from another fork.
    """
    if has_chain_data(data_dir):
        raise SnapshotError("this box already has chain data")
    base = url.rstrip("/") + "/"
    if not keyring:
        if not allow_unsigned:
            raise SnapshotError("no signature key is configured")
        if urllib.parse.urlparse(base).scheme not in ("https", "file"):
            raise SnapshotError("unsigned snapshots must come over https")
    work = os.path.join(data_dir, "snapshot.tmp")
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(work)
    try:
        manifest_path = os.path.join(work, MANIFEST)
        with open(manifest_path, "wb") as f:
            f.write(fetch(base + MANIFEST, 65536))
        if keyring:
            signature_path = os.path.join(work, SIGNATURE)
            with open(signature_path, "wb") as f:
                f.write(fetch(base + SIGNATURE, 65536))
            verify_signature(manifest_path, signature_path, keyring)
        try:
            with open(manifest_path) as f:
                m = json.load(f)
            name, sha256 = m["archive"], m["sha256"]
            size, data_size, height = int(m["size"]), int(m["data_size"]), int(m["height"])
            block_id, identity = m["block_id"], (m["network"], m["chain_id"], m["genesis"])
            if m["format"] != 1 or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name) or min(size, data_size, height) < 1:
                raise ValueError
        except (ValueError, KeyError, TypeError):
            raise SnapshotError("the manifest is not one this version understands") from None
        if identity != (network, *chain_identity(conf_path)):
            raise SnapshotError("the snapshot is for a different network")
        if public:
            try:
                header = public(f"/blocks/headers/at/{height}")
                theirs = header.get("id") or header.get("signature")
            except Exception:
                theirs = None  # unreachable: the signature and checksum still hold
            if theirs and theirs != block_id:
                raise SnapshotError(f"block {height} does not match the public network")
        if shutil.disk_usage(data_dir).free < size + data_size + SPARE_BYTES:
            raise SnapshotError("not enough free storage for the snapshot")
        archive = os.path.join(work, "archive")
        download(base + name, archive, size, sha256, progress)
        extract(archive, work, data_size)
        target = os.path.join(data_dir, "data")
        if os.path.isdir(target):
            os.rmdir(target)  # known to be empty
        os.rename(os.path.join(work, "data"), target)
        return height
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main(argv):
    parser = argparse.ArgumentParser(description="Publish a DecentralChain chain snapshot.")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("publish")
    p.add_argument("--network", required=True, choices=sorted(CHAIN_IDS))
    p.add_argument("--out", required=True, help="directory to serve over https")
    p.add_argument("--data-dir", default="/var/lib/decentralchain")
    p.add_argument("--api", default="http://127.0.0.1:6869")
    p.add_argument("--gpg-key", default=os.environ.get("DCC_SNAPSHOT_GPG_KEY", ""))
    p.add_argument("--stop-command", default="systemctl stop decentralchain-node.service")
    p.add_argument("--start-command", default="systemctl start decentralchain-node.service")
    a = parser.parse_args(argv)

    def api(path):
        with urllib.request.urlopen(a.api + path, timeout=30) as r:
            return json.load(r)

    def command(line):
        return lambda: subprocess.run(line.split(), check=True)

    try:
        m = publish(a.data_dir, a.out, a.network, api, command(a.stop_command), command(a.start_command), a.gpg_key)
    except (SnapshotError, OSError, subprocess.CalledProcessError) as e:
        sys.exit(f"publish failed: {e}")
    signed = "signed" if a.gpg_key else "NOT signed"
    print(f"Published {m['archive']} (height {m['height']}, sha256 {m['sha256']}, {signed}) in {a.out}")


if __name__ == "__main__":
    main(sys.argv[1:])
