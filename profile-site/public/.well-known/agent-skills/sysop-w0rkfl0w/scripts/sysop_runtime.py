#!/usr/bin/env python3
"""SYSOP runtime. Python 3.9+, standard library only; never executes remote content."""
from __future__ import annotations

import argparse
import base64
import contextlib
import fcntl
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request

SKILL_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ORIGIN = "https://system8.com.au/.well-known/skills/sysop-w0rkfl0w"
ENV_KEYS = {
    "SYSOP_REMOTE_BASE_URL", "SYSOP_CACHE_DIR", "SYSOP_MANIFEST_SHA256",
    "SYSOP_EXPANSION_SYNC_TOKEN", "TS_AUTHKEY", "TS_HOSTNAME", "TS_TAGS",
    "TS_ENABLE_SSH", "TS_EPHEMERAL", "TS_USE_SUDO", "SYSOP_HUB_HOST",
    "SYSOP_HUB_USER", "SYSOP_MESH_USER", "CODEX_REMOTE_USER", "HERMES_SSH_USER",
    "SYSOP_PEER_HOSTS", "SYSOP_PEER_TAGS", "SYSOP_SSH_DIR", "SYSOP_SSH_MODE",
    "SYSOP_OPENSSH_PORT", "SYSOP_KNOWN_HOSTS_FILE", "SYSOP_REGISTER_KEY",
    "SYSOP_IMPORT_APPROVED_KEYS", "SYSOP_APPROVED_PEERS", "SYSOP_APPROVED_KEY_FINGERPRINTS",
}
NAME_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9-]{0,62}\Z")
USER_RE = re.compile(r"[a-z_][a-z0-9_-]{0,31}\Z")
MODULE_RE = re.compile(r"(?:SKILL\.md|references/[a-zA-Z0-9][a-zA-Z0-9_.-]*\.md)\Z")
MAX_DOWNLOAD = 2 * 1024 * 1024


class SysopError(Exception):
    pass


def fail(message):
    raise SysopError(message)


def load_config(path=None, required=False):
    """Read literal dotenv values, without shell expansion or exporting secrets."""
    selected = path or os.environ.get("SYSOP_ENV_PATH")
    source = Path(selected).expanduser() if selected else Path.cwd() / ".env"
    if not source.exists():
        if selected or required:
            fail("Configuration file missing; use --env with a local mode-0600 .env file.")
        return {}
    if not source.is_file():
        fail("Configuration path must be a regular file.")
    result = {}
    for number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            fail(f"Invalid configuration assignment at line {number}.")
        key, value = line.split("=", 1)
        key = key.strip()
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
            fail(f"Invalid configuration key at line {number}.")
        if key not in ENV_KEYS:
            continue
        try:
            pieces = shlex.split(value, comments=True, posix=True)
        except ValueError:
            fail(f"Invalid quoting at configuration line {number}.")
        if len(pieces) > 1:
            fail(f"Quote values containing spaces at configuration line {number}.")
        if key in result:
            fail(f"Duplicate configuration key at line {number}.")
        result[key] = pieces[0] if pieces else ""
    if (result.get("TS_AUTHKEY") or result.get("SYSOP_EXPANSION_SYNC_TOKEN")) and source.stat().st_mode & 0o077:
        fail("Configuration containing credentials must have mode 0600; run chmod 600 on it.")
    return result


def boolean(config, key, default=False):
    value = config.get(key, str(default)).lower()
    if value not in {"true", "false"}:
        fail(f"{key} must be true or false.")
    return value == "true"


def safe_path(value, default):
    path = Path(value or default).expanduser().absolute()
    if any(c in str(path) for c in ('\n', '\r', '\0', '"', '%', '\\', '$', '{', '}')):
        fail("Local paths cannot contain newlines, quotes, NUL, backslashes, dollar signs, braces, or percent escapes.")
    return path


def private_dir(path):
    if path.is_symlink():
        fail("Refusing to write through a directory symlink.")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not path.is_dir() or path.stat().st_uid != os.geteuid():
        fail("Writable state directory must be owned by the current user.")
    path.chmod(0o700)


def atomic_write(path, data, mode=0o600):
    if path.is_symlink():
        fail("Refusing to replace a symlink.")
    fd, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data if isinstance(data, bytes) else data.encode("utf-8"))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(name, mode)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


@contextlib.contextmanager
def locked(path):
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def digest(value):
    if not isinstance(value, str):
        fail("Manifest digests must be strings.")
    value = value.removeprefix("sha256:").lower()
    if not re.fullmatch(r"[0-9a-f]{64}", value):
        fail("Manifest and file digests must be SHA-256 hexadecimal values.")
    return value


class SameOriginRedirect(urllib.request.HTTPRedirectHandler):
    def __init__(self, origin):
        self.origin = origin

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlsplit(newurl)
        if (target.scheme, target.hostname, target.port or 443) != self.origin:
            fail("Refusing a cross-origin or non-HTTPS redirect.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download(url, token=""):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        fail("Expansion URLs must use HTTPS without embedded credentials.")
    headers = {"User-Agent": "System8-SYSOP/1.0", "Accept": "text/plain, application/json"}
    if token:
        if "\n" in token or "\r" in token:
            fail("Invalid expansion credential.")
        headers["Authorization"] = f"Bearer {token}"
    origin = (parsed.scheme, parsed.hostname, parsed.port or 443)
    opener = urllib.request.build_opener(SameOriginRedirect(origin))
    try:
        with opener.open(urllib.request.Request(url, headers=headers), timeout=20) as response:
            data = response.read(MAX_DOWNLOAD + 1)
    except (urllib.error.URLError, TimeoutError, OSError):
        fail("Expansion download failed; the current cache has been retained.")
    if len(data) > MAX_DOWNLOAD:
        fail("Expansion exceeds the maximum download size.")
    return data


def sync(config, args, fetch=download):
    base = config.get("SYSOP_REMOTE_BASE_URL", DEFAULT_ORIGIN).rstrip("/")
    parsed = urllib.parse.urlsplit(base)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment:
        fail("Expansion base must be an HTTPS origin/path without credentials, query, or fragment.")
    pin = args.manifest_sha256 or config.get("SYSOP_MANIFEST_SHA256")
    bundled = SKILL_ROOT / "checksums.json"
    if not pin:
        if not bundled.is_file():
            fail("No trusted manifest: use --manifest-sha256 from a reviewed release, or install the bundled checksums.json.")
        pin = sha256(bundled.read_bytes())
    pin = digest(pin)
    token = config.get("SYSOP_EXPANSION_SYNC_TOKEN", "")
    raw = fetch(base + "/checksums.json", token)
    if sha256(raw) != pin:
        fail("Remote manifest differs from the approved digest; current cache retained. Review the release before changing the pin.")
    try:
        manifest = json.loads(raw)
        files = manifest["files"]
        if manifest.get("schema_version") != 1 or manifest.get("skill") != "sysop-w0rkfl0w" or not isinstance(files, dict):
            raise ValueError
    except (ValueError, KeyError, TypeError):
        fail("Invalid pinned checksum manifest.")
    selected = args.module or sorted(name for name in files if MODULE_RE.fullmatch(name))
    if not selected:
        fail("No Markdown modules selected.")
    for name in selected:
        if not MODULE_RE.fullmatch(name) or name not in files:
            fail("Requested module must be SKILL.md or a listed references/*.md file.")
        digest(files[name])
    cache = safe_path(config.get("SYSOP_CACHE_DIR"), "~/.cache/sysop-w0rkfl0w")
    private_dir(cache)
    generations = cache / "generations"
    private_dir(generations)
    with locked(cache / ".sync.lock"):
        stage = Path(tempfile.mkdtemp(prefix="stage-", dir=generations))
        try:
            # Keep verified modules from the same approved release when fetching
            # another module on demand. Never carry older-release bytes forward.
            current = cache / "current"
            cached = []
            if current.is_symlink():
                previous = current.resolve()
                if previous.parent != generations:
                    fail("Cache current points outside managed generations.")
                old_manifest = previous / "checksums.json"
                if old_manifest.is_file() and sha256(old_manifest.read_bytes()) == pin:
                    for name, expected in files.items():
                        if MODULE_RE.fullmatch(name) and name not in selected:
                            old = previous / name
                            if old.is_file() and not old.is_symlink():
                                prior_bytes = old.read_bytes()
                                if sha256(prior_bytes) == digest(expected):
                                    target = stage / name
                                    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                                    atomic_write(target, prior_bytes)
                                    cached.append(name)
            for name in selected:
                data = fetch(base + "/" + name, token)
                if sha256(data) != digest(files[name]):
                    fail(f"Checksum mismatch for {name}; current cache retained.")
                try:
                    decoded = data.decode("utf-8")
                except UnicodeDecodeError:
                    fail(f"Module {name} is not UTF-8 Markdown.")
                if not decoded.strip() or "\0" in decoded:
                    fail(f"Module {name} is empty or contains NUL.")
                target = stage / name
                target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                atomic_write(target, data)
            atomic_write(stage / "checksums.json", raw)
            atomic_write(stage / "receipt.json", json.dumps({"manifest_sha256": pin, "modules": sorted(set(selected + cached))}, indent=2) + "\n")
            if current.exists() and not current.is_symlink():
                fail("Cache current must be absent or the managed generation symlink.")
            link = cache / (".current-" + stage.name)
            try:
                link.symlink_to(stage.relative_to(cache), target_is_directory=True)
                os.replace(link, current)
            finally:
                if link.is_symlink():
                    link.unlink()
        except BaseException:
            shutil.rmtree(stage)
            raise
    print(f"Synchronized {len(selected)} verified Markdown modules: {cache / 'current'}")
    return 0


def run(command, *, input_data=None):
    try:
        result = subprocess.run(command, input=input_data, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, check=False, text=True, timeout=45)
    except subprocess.TimeoutExpired:
        fail(f"{Path(command[0]).name} exceeded the 45-second operation timeout.")
    except OSError:
        fail(f"Required command unavailable: {Path(command[0]).name}.")
    if result.returncode:
        # Do not echo subprocess output: authentication tools may print credentials or login links.
        fail(f"{Path(command[0]).name} failed (exit {result.returncode}); inspect it locally.")
    return result.stdout


def tailscale_prefix(config):
    return ["sudo", "-n", "tailscale"] if boolean(config, "TS_USE_SUDO") else ["tailscale"]


def read_status():
    try:
        response = subprocess.run(["tailscale", "status", "--json"], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, check=False)
        value = json.loads(response.stdout)
    except OSError:
        fail("Tailscale CLI is unavailable.")
    except ValueError:
        fail("Tailscale returned invalid status JSON.")
    if not isinstance(value, dict) or not isinstance(value.get("BackendState"), str):
        fail("Tailscale returned an unsupported status format.")
    return value


def split_values(config, key, default=""):
    return [part.strip() for part in config.get(key, default).split(",") if part.strip()]


def validated_user(value):
    if not USER_RE.fullmatch(value):
        fail("SSH account names must be explicit Unix usernames.")
    return value


def validated_host(value):
    value = value.rstrip(".").lower()
    if len(value) > 253 or not all(NAME_RE.fullmatch(part) for part in value.split(".")):
        fail("Invalid MagicDNS hostname.")
    return value


def peer_targets(status, config):
    tags = set(split_values(config, "SYSOP_PEER_TAGS", "tag:sysop-hub,tag:sysop-agent"))
    if not tags or not all(re.fullmatch(r"tag:[a-zA-Z][a-zA-Z0-9-]*", tag) for tag in tags):
        fail("SYSOP_PEER_TAGS must contain explicit Tailscale tags.")
    requested = {validated_host(value) for value in split_values(config, "SYSOP_PEER_HOSTS")}
    peers = status.get("Peer") or {}
    if not isinstance(peers, dict):
        fail("Unsupported Tailscale peer format.")
    found, aliases, matches = [], set(), set()
    for peer in peers.values():
        if not isinstance(peer, dict) or not tags.intersection(peer.get("Tags") or []):
            continue
        host = validated_host(peer.get("HostName", "")).split(".")[0]
        target = validated_host(peer.get("DNSName") or "")
        if requested and not requested.intersection({host, target}):
            continue
        if host in aliases:
            fail("Duplicate peer hostnames; use unique Tailscale hostnames before generating aliases.")
        aliases.add(host)
        matches.update({host, target})
        found.append((host, target))
    if requested - matches:
        fail("Some requested peers are absent or lack an allowed tag.")
    return sorted(found)


def native_hostkey_options(ssh_dir):
    return ["    StrictHostKeyChecking accept-new", f'    UserKnownHostsFile "{ssh_dir / "sysop_known_hosts"}"']


def render_ssh_config(peers, config, ssh_dir):
    mode = config.get("SYSOP_SSH_MODE", "native")
    if mode not in {"native", "openssh"}:
        fail("SYSOP_SSH_MODE must be native or openssh.")
    port = 22
    known_hosts = None
    if mode == "openssh":
        try:
            port = int(config.get("SYSOP_OPENSSH_PORT", "2222"))
        except ValueError:
            fail("Invalid OpenSSH port.")
        if port == 22 or not 1 <= port <= 65535:
            fail("Ordinary OpenSSH requires an explicit non-22 port; Tailscale SSH owns tailnet port 22.")
        if not config.get("SYSOP_KNOWN_HOSTS_FILE"):
            fail("OpenSSH mode requires SYSOP_KNOWN_HOSTS_FILE with verified server host keys.")
        known_hosts = safe_path(config["SYSOP_KNOWN_HOSTS_FILE"], "")
        if not known_hosts.is_file() or known_hosts.is_symlink():
            fail("Pinned known_hosts must be a regular local file.")
        for _, target in peers:
            result = subprocess.run(["ssh-keygen", "-F", f"[{target}]:{port}", "-f", str(known_hosts)],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            if result.returncode or not any(line and not line.startswith("#") for line in result.stdout.splitlines()):
                fail("Pinned known_hosts lacks a selected target and port.")
    users = [validated_user(config.get(key, default)) for key, default in
             [("SYSOP_MESH_USER", "sysop"), ("CODEX_REMOTE_USER", "codex"), ("HERMES_SSH_USER", "hermes")]]
    lines = ["# Managed by SYSOP. Client aliases only; these do not grant server access.",
             "# Native host keys use first-use trust; tailscale ssh verifies via the control plane.", ""]
    for host, target in peers:
        for prefix, user in zip(("sysop", "codex", "hermes"), users):
            lines += [f"Host {prefix}-{host}", f"    HostName {target}", f"    User {user}", f"    Port {port}",
                      "    ForwardAgent no", "    ServerAliveInterval 30", "    ServerAliveCountMax 3",
                      "    ControlMaster auto", f'    ControlPath "{ssh_dir / "cm" / "%C"}"',
                      "    ControlPersist 5m"]
            if mode == "native":
                lines += ["    ProxyCommand tailscale nc %h %p"] + native_hostkey_options(ssh_dir)
            else:
                lines += [f'    IdentityFile "{ssh_dir / "id_ed25519_sysop"}"', "    IdentitiesOnly yes",
                          "    StrictHostKeyChecking yes", f'    UserKnownHostsFile "{known_hosts}"']
            lines += [""]
    return "\n".join(lines)


def install_ssh_config(ssh_dir, content):
    private_dir(ssh_dir)
    private_dir(ssh_dir / "config.d")
    private_dir(ssh_dir / "cm")
    with locked(ssh_dir / ".sysop.lock"):
        main = ssh_dir / "config"
        if main.is_symlink():
            fail("Existing SSH config is a symlink; integrate config.d/sysop-tailnet.conf manually.")
        original = main.read_text(encoding="utf-8") if main.exists() else ""
        include = f'Include "{ssh_dir / "config.d" / "sysop-tailnet.conf"}"'
        if include not in original.splitlines():
            if main.exists() and not (ssh_dir / "config.pre-sysop").exists():
                atomic_write(ssh_dir / "config.pre-sysop", original)
            # Prepending before Host blocks keeps the include at global scope.
            atomic_write(main, include + "\n" + original)
        atomic_write(ssh_dir / "config.d" / "sysop-tailnet.conf", content)


def public_key(value):
    if not isinstance(value, str):
        fail("Public key must be text.")
    fields = value.strip().split()
    if len(fields) < 2 or fields[0] != "ssh-ed25519" or "\n" in value.strip():
        fail("Only a single Ed25519 public key is accepted.")
    try:
        raw = base64.b64decode(fields[1], validate=True)
        offset = 0
        parts = []
        for _ in range(2):
            length = struct.unpack(">I", raw[offset:offset + 4])[0]
            offset += 4
            parts.append(raw[offset:offset + length])
            offset += length
        if parts[0] != b"ssh-ed25519" or len(parts[1]) != 32 or offset != len(raw):
            raise ValueError
    except (ValueError, struct.error):
        fail("Malformed Ed25519 public key.")
    return " ".join(fields[:2])


def fingerprint(key):
    raw = base64.b64decode(public_key(key).split()[1])
    return "SHA256:" + base64.b64encode(hashlib.sha256(raw).digest()).decode().rstrip("=")


def ensure_key(ssh_dir):
    private_dir(ssh_dir)
    key = ssh_dir / "id_ed25519_sysop"
    if key.is_symlink() or key.with_suffix(".pub").is_symlink():
        fail("Refusing SSH identity symlinks.")
    if not key.exists():
        run(["ssh-keygen", "-t", "ed25519", "-N", "", "-C", "sysop-mesh", "-f", str(key)])
    if key.stat().st_mode & 0o077:
        fail("Existing SYSOP private key must have mode 0600.")
    # Derive from the private half; never trust a stale .pub file.
    derived = public_key(run(["ssh-keygen", "-y", "-f", str(key)]))
    atomic_write(key.with_suffix(".pub"), derived + "\n", 0o644)
    return derived


def registry_request(config, request):
    host = validated_host(config.get("SYSOP_HUB_HOST", ""))
    user = validated_user(config.get("SYSOP_HUB_USER", "sysop-registry"))
    # The remote command is constant. All untrusted values travel as JSON on stdin.
    # Tailscale takes destination FIRST, then passes remaining args to OpenSSH.
    # https://github.com/tailscale/tailscale/blob/main/cmd/tailscale/cli/ssh.go
    command = ["tailscale", "ssh", f"{user}@{host}", "-o", "BatchMode=yes",
               "-o", "ConnectTimeout=15", "python3 /usr/local/lib/sysop-w0rkfl0w/mesh-registry.py"]
    try:
        result = json.loads(run(command, input_data=json.dumps(request) + "\n"))
    except ValueError:
        fail("Hub returned invalid registry JSON.")
    if not isinstance(result, dict) or result.get("ok") is not True:
        fail("Hub rejected the registry request.")
    return result


def approved_key_lines(records, requested, pins):
    if not isinstance(records, list):
        fail("Hub returned invalid approved records.")
    output, seen = [], set()
    for record in records:
        if not isinstance(record, dict):
            fail("Hub returned invalid approved record.")
        node = record.get("node", "")
        if node not in requested or node in seen or not NAME_RE.fullmatch(node):
            fail("Unexpected or duplicate approved peer.")
        key = public_key(record.get("public_key", ""))
        if pins.get(node) != fingerprint(key):
            fail("Approved peer key differs from its locally pinned fingerprint.")
        sources = record.get("sources")
        if not isinstance(sources, list) or not sources:
            fail("Approved keys require explicit source addresses.")
        normalized = []
        for source in sources:
            try:
                address = ipaddress.ip_address(source)
            except ValueError:
                fail("Approved sources must be individual Tailscale IP addresses.")
            network = ipaddress.ip_network("100.64.0.0/10") if address.version == 4 else ipaddress.ip_network("fd7a:115c:a1e0::/48")
            if address not in network:
                fail("Approved sources must be Tailscale IP addresses.")
            normalized.append(str(address))
        output.append(f'from="{",".join(normalized)}",no-agent-forwarding,no-X11-forwarding {key} sysop-mesh:{node}')
        seen.add(node)
    if seen != set(requested):
        fail("One or more requested peers have no approved registry entry.")
    return sorted(output)


def install_approved_keys(ssh_dir, lines):
    private_dir(ssh_dir)
    with locked(ssh_dir / ".sysop.lock"):
        path = ssh_dir / "authorized_keys"
        if path.is_symlink():
            fail("Refusing to replace an authorized_keys symlink.")
        original = path.read_text(encoding="utf-8") if path.exists() else ""
        kept = [line for line in original.splitlines() if not re.search(r"\s+sysop-mesh:[a-zA-Z0-9-]+$", line)]
        if path.exists() and not (ssh_dir / "authorized_keys.pre-sysop").exists():
            atomic_write(ssh_dir / "authorized_keys.pre-sysop", original)
        atomic_write(path, "\n".join(kept + lines) + "\n")


def mesh(config, args):
    if args.remove_managed_keys:
        if args.register_key or args.import_approved_keys or args.run:
            fail("Managed-key removal cannot be combined with registration, import, or a workload.")
        if args.apply:
            ssh_dir = safe_path(config.get("SYSOP_SSH_DIR"), "~/.ssh")
            if ssh_dir.exists():
                install_approved_keys(ssh_dir, [])
            print("Removed local SYSOP-managed key entries; unmanaged keys retained.")
        else:
            print("Plan: remove local SYSOP-managed key entries. Use --apply; no Tailscale access is required.")
        return 0
    status = read_status()
    state = status["BackendState"]
    if state not in {"Running", "NeedsLogin"}:
        fail("Tailscale must be Running or a new node in NeedsLogin state; preserve existing stopped/error configurations.")
    ephemeral = boolean(config, "TS_EPHEMERAL")
    if ephemeral and (not args.run or state != "NeedsLogin"):
        fail("Ephemeral mode requires a new logged-out node and --run COMMAND; existing sessions are never logged out.")
    register = args.register_key or boolean(config, "SYSOP_REGISTER_KEY")
    pull = args.import_approved_keys or boolean(config, "SYSOP_IMPORT_APPROVED_KEYS")
    requested = split_values(config, "SYSOP_APPROVED_PEERS")
    pins = {}
    for item in split_values(config, "SYSOP_APPROVED_KEY_FINGERPRINTS"):
        if "=" not in item:
            fail("Fingerprint pins must use node=SHA256:fingerprint entries.")
        node, pin = item.split("=", 1)
        if node in pins or not NAME_RE.fullmatch(node) or not re.fullmatch(r"SHA256:[A-Za-z0-9+/]{43}", pin):
            fail("Invalid or duplicate peer fingerprint pin.")
        pins[node] = pin
    if pull and (not requested or not all(NAME_RE.fullmatch(node) for node in requested)):
        fail("Key import requires explicit SYSOP_APPROVED_PEERS node names.")
    if pull and (set(pins) != set(requested) or config.get("SYSOP_SSH_MODE") != "openssh"):
        fail("Key import requires openssh mode and exactly one local fingerprint pin per requested peer.")
    if register or pull:
        validated_host(config.get("SYSOP_HUB_HOST", ""))
        validated_user(config.get("SYSOP_HUB_USER", "sysop-registry"))
    if state == "NeedsLogin" and not config.get("TS_AUTHKEY"):
        fail("New node requires a Tailscale auth key in the local .env.")
    tags = []
    hostname = config.get("TS_HOSTNAME", "")
    if state == "NeedsLogin":
        tags = split_values(config, "TS_TAGS", "tag:sysop-agent")
        if not tags or not all(re.fullmatch(r"tag:[a-zA-Z][a-zA-Z0-9-]*", item) for item in tags):
            fail("New nodes require explicit valid TS_TAGS.")
        if hostname and not NAME_RE.fullmatch(hostname):
            fail("TS_HOSTNAME must be one safe hostname label.")
    if register:
        node = hostname or status.get("Self", {}).get("HostName", "")
        if not isinstance(node, str) or not NAME_RE.fullmatch(node):
            fail("Registration requires a safe TS_HOSTNAME or Tailscale self hostname.")
    boolean(config, "TS_ENABLE_SSH")
    boolean(config, "TS_USE_SUDO")
    ssh_dir = safe_path(config.get("SYSOP_SSH_DIR"), "~/.ssh")
    peers = peer_targets(status, config) if state == "Running" else []
    content = render_ssh_config(peers, config, ssh_dir)
    print(f"Plan: state={state}; mode={config.get('SYSOP_SSH_MODE', 'native')}; aliases={len(peers) * 3}; register={register}; import={pull}.")
    if not args.apply:
        print("Inspection complete; no node, SSH, or registry changes. Use --apply to execute this plan.")
        return 0
    owned_join = False
    prefix = tailscale_prefix(config)
    try:
        if state == "NeedsLogin":
            args_up = prefix + ["up", "--advertise-tags=" + ",".join(tags)]
            if hostname:
                args_up += ["--hostname=" + hostname]
            if boolean(config, "TS_ENABLE_SSH"):
                args_up += ["--ssh"]
            with tempfile.TemporaryDirectory(prefix="sysop-auth-") as secret_dir:
                secret = Path(secret_dir) / "authkey"
                atomic_write(secret, config["TS_AUTHKEY"])
                run(args_up + ["--auth-key=file:" + str(secret)])
            owned_join = True
            status = read_status()
            if status["BackendState"] != "Running":
                fail("Tailscale join did not reach Running.")
            peers = peer_targets(status, config)
            content = render_ssh_config(peers, config, ssh_dir)
        elif boolean(config, "TS_ENABLE_SSH"):
            run(prefix + ["set", "--ssh"])
        if register or config.get("SYSOP_SSH_MODE") == "openssh":
            key = ensure_key(ssh_dir)
            if register:
                node = config.get("TS_HOSTNAME") or status.get("Self", {}).get("HostName", "")
                if not NAME_RE.fullmatch(node):
                    fail("Registration requires a safe TS_HOSTNAME or Tailscale self hostname.")
                registry_request(config, {"operation": "register", "node": node, "public_key": key})
                print("Public key submitted for administrator approval; no access was granted.")
        if pull:
            response = registry_request(config, {"operation": "get-approved", "nodes": requested})
            install_approved_keys(ssh_dir, approved_key_lines(response.get("records"), requested, pins))
        install_ssh_config(ssh_dir, content)
        print(f"Installed {len(peers) * 3} SSH aliases. No sshd or tailnet policy changes were made.")
        if args.run:
            command = args.run[1:] if args.run[0] == "--" else args.run
            if not command:
                fail("--run needs a workload command.")
            return subprocess.call(command)
        return 0
    finally:
        if ephemeral and owned_join:
            run(prefix + ["logout"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sync_parser = sub.add_parser("sync", help="Fetch only pinned Markdown; never execute downloaded files.")
    sync_parser.add_argument("--env")
    sync_parser.add_argument("--manifest-sha256")
    sync_parser.add_argument("--module", action="append", help="Repeat for selected SKILL.md or references/*.md modules.")
    mesh_parser = sub.add_parser("mesh", help="Inspect by default; --apply enables explicit node/local changes.")
    mesh_parser.add_argument("--env")
    mode = mesh_parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true")
    mode.add_argument("--check", action="store_true")
    mesh_parser.add_argument("--register-key", action="store_true")
    mesh_parser.add_argument("--import-approved-keys", action="store_true")
    mesh_parser.add_argument("--remove-managed-keys", action="store_true", help="Remove only local sysop-mesh entries, including while offline.")
    mesh_parser.add_argument("--run", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    try:
        config = load_config(args.env, required=args.command == "mesh" and args.apply)
        return sync(config, args) if args.command == "sync" else mesh(config, args)
    except (SysopError, OSError) as error:
        print(f"SYSOP error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
