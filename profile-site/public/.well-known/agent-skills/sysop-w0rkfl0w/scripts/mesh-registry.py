#!/usr/bin/env python3
"""Hub helper: JSON stdin registration/read, explicit local root approval commands.

Install this file beside sysop_runtime.py in the root-owned directory
/usr/local/lib/sysop-w0rkfl0w/. Use a dedicated, non-sudo registry account.
Public keys are never secrets.
"""
from __future__ import annotations

import argparse
import ipaddress
import json
import os
from pathlib import Path
import stat
import sys

from sysop_runtime import NAME_RE, SysopError, atomic_write, fail, fingerprint, locked, private_dir, public_key

APPROVED_DIR = Path("/etc/sysop-mesh/approved")


def node_name(value):
    if not isinstance(value, str) or not NAME_RE.fullmatch(value):
        fail("Invalid node name.")
    return value


def normalize_sources(sources):
    result = []
    for source in sources:
        try:
            value = ipaddress.ip_address(source)
        except ValueError:
            fail("Sources must be individual Tailscale IP addresses.")
        network = ipaddress.ip_network("100.64.0.0/10") if value.version == 4 else ipaddress.ip_network("fd7a:115c:a1e0::/48")
        if value not in network:
            fail("Source is outside Tailscale address ranges.")
        result.append(str(value))
    if not result:
        fail("At least one source address is required.")
    return sorted(set(result))


def read_approved(node, directory=APPROVED_DIR):
    path = directory / (node_name(node) + ".json")
    # The registry service account must not be able to modify approved material.
    for item in (directory.parent, directory, path):
        info = item.lstat()
        if stat.S_ISLNK(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            fail("Approved registry files and directories must be root-owned and not group/world writable.")
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("node") != node:
        fail("Approved record does not match the requested node.")
    key = public_key(data.get("public_key", ""))
    return {"node": node, "public_key": key, "fingerprint": fingerprint(key),
            "sources": normalize_sources(data.get("sources", []))}


def handle_request(request, pending_dir=None, approved_reader=read_approved):
    if not isinstance(request, dict):
        fail("Expected a JSON object.")
    if request.get("operation") == "register":
        node = node_name(request.get("node"))
        key = public_key(request.get("public_key", ""))
        pending = pending_dir or Path.home() / ".sysop-mesh" / "pending"
        private_dir(pending)
        with locked(pending / ".lock"):
            atomic_write(pending / (node + ".json"), json.dumps({"node": node, "public_key": key,
                         "fingerprint": fingerprint(key)}, indent=2) + "\n")
        return {"ok": True, "status": "pending", "fingerprint": fingerprint(key)}
    if request.get("operation") == "get-approved":
        nodes = request.get("nodes")
        if not isinstance(nodes, list) or not 1 <= len(nodes) <= 64 or len(set(nodes)) != len(nodes):
            fail("Provide one to 64 unique node names.")
        return {"ok": True, "records": [approved_reader(node_name(node)) for node in nodes]}
    fail("Only register and get-approved are available over JSON stdin.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command")
    approve = sub.add_parser("approve", help="Local administrator approval; requires root.")
    approve.add_argument("--node", required=True)
    approve.add_argument("--public-key-file", required=True)
    approve.add_argument("--source", action="append", required=True)
    revoke = sub.add_parser("revoke", help="Remove registry approval; consumers must resync/remove local grants.")
    revoke.add_argument("--node", required=True)
    args = parser.parse_args()
    try:
        if args.command:
            if os.geteuid() != 0:
                fail("Approval and revocation require a local administrator running as root.")
            node = node_name(args.node)
            directory = APPROVED_DIR
            if directory.is_symlink() or directory.parent.is_symlink():
                fail("Approved registry cannot be a symlink.")
            directory.mkdir(parents=True, mode=0o755, exist_ok=True)
            directory.chmod(0o755)
            if args.command == "approve":
                key = public_key(Path(args.public_key_file).read_text(encoding="utf-8"))
                record = {"node": node, "public_key": key, "fingerprint": fingerprint(key),
                          "sources": normalize_sources(args.source)}
                atomic_write(directory / (node + ".json"), json.dumps(record, indent=2) + "\n", mode=0o644)
                print(json.dumps({"ok": True, "node": node, "fingerprint": fingerprint(key)}))
            else:
                (directory / (node + ".json")).unlink(missing_ok=True)
                print(json.dumps({"ok": True, "node": node, "status": "revoked", "local_grants": "Remove or resync separately."}))
            return 0
        raw = sys.stdin.buffer.read(131073)
        if len(raw) > 131072:
            fail("Request too large.")
        print(json.dumps(handle_request(json.loads(raw))))
        return 0
    except (SysopError, ValueError, OSError, TypeError):
        # Avoid returning filesystem paths or private topology in protocol errors.
        print(json.dumps({"ok": False, "error": "Registry request rejected; check the local approved configuration."}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
