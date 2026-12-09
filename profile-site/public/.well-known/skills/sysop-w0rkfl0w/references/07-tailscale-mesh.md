# Tailscale mesh and approved public-key exchange

## Prerequisites and scope

The helpers prepare explicitly authorised machines. They do not install
Tailscale, edit the tailnet admin policy, create OS accounts, reconfigure sshd or
open a public firewall. Require Bash, Python 3.9+, OpenSSH and a running Tailscale
daemon. Destination users must already exist. Review the supplied policy template
and merge the applicable rules into the existing tailnet policy; do not replace
unrelated rules.

Use a private dotenv file with literal values. Keep it outside published assets
and restrict its permissions. Do not source it as shell code. Never commit real
auth keys, private keys, host identifiers or usernames. Inspect the read-only
check output before applying changes:

```bash
bash scripts/ts-mesh-bootstrap.sh --check --env /absolute/path/to/.env
```

The check reports readiness without joining a network or writing SSH files.
`--apply` is the explicit mutation step. Copy the bundled
[configuration template](../assets/env.example) to the private environment path
and consult `--help` for the command options.

## Two authentication modes

| Mode | Transport and authentication | Requirements |
| --- | --- | --- |
| Native | Tailnet port 22; Tailscale node identity and SSH policy | Supported Tailscale SSH server; existing OS user; matching network and SSH rules |
| OpenSSH | Separate configured SSH listener; Ed25519 key | Existing sshd listener, explicit port, approved public key and pinned host keys |

When native Tailscale SSH is enabled, Tailscale intercepts tailnet port 22.
Ordinary `authorized_keys` entries do not authenticate those native sessions.
An `IdentityFile` directive on an alias still pointing to port 22 does not change
this. Use a distinct, explicitly configured OpenSSH port for explicit-key mode.
The helper does not create that listener.

Tailscale documents native SSH server support for Linux and the open-source
`tailscale`/`tailscaled` macOS distribution. Other macOS distributions and Windows
must not be assumed to support server mode. A supported client can connect to a
supported destination. Validate the actual runtime rather than inferring support
from the presence of a Tailscale binary.

## Preserve node identity

Inspect status before changes. An already running node retains its identity,
tags, DNS and routing settings. Do not run an unconditional `tailscale up` that
overwrites existing preferences. Join only when the daemon needs login, using the
explicit configuration and an appropriately scoped key. Pass an auth key through
a private temporary file rather than exposing it in process arguments or logs.

Tagged nodes require suitable tag ownership and policy. Tags are machine
identities, not an automatic replacement for a human user's laptop identity.
An agent role must not silently gain fleet-wide non-root access. Review each
source/destination and account grant.

## Registry and key lifecycle

Create a dedicated Ed25519 client key only during explicit OpenSSH preparation.
Keep its private half on the originating machine. A trusted hub registry accepts
structured registration over an authenticated connection and records a pending
public key. Registration is not approval.

An administrator approves the intended node/key association separately. Clients
pull only explicitly selected approved public keys. Manage a bounded block in the
local authorised-keys file; preserve unrelated entries, lock concurrent updates
and use atomic replacement. Removing an approval requires resynchronisation on
affected destinations; no uninstalled daemon provides automatic revocation.

Use the fixed registry helper with a structured stdin payload. Never interpolate
hostnames, key text or registry paths into a remote shell command. Reject malformed
keys and path traversal. Pin ordinary SSH host keys out of band; first-use trust
and a `ssh-keyscan` result alone do not prove server identity.

## Install the optional registry

On the hub, install the reviewed helper as root-owned code. The dedicated
`sysop-registry` Unix account must already exist without sudo access.

```bash
sudo install -d -o root -m 0755 /usr/local/lib/sysop-w0rkfl0w
sudo install -o root -m 0644 scripts/sysop_runtime.py scripts/mesh-registry.py /usr/local/lib/sysop-w0rkfl0w/
```

Run these commands from the installed skill directory. From a repository checkout,
prefix the script paths with `skills/sysop-w0rkfl0w/`. Pending submissions live in
that registry account's `~/.sysop-mesh/pending`. Approved records live in
root-owned `/etc/sysop-mesh/approved`.

Configure the hub hostname, registry account and desired SSH mode in the node's
private environment file, then submit the node's public key:

```bash
bash scripts/ts-mesh-bootstrap.sh --env /absolute/path/to/.env --apply --register-key
```

The administrator independently verifies the node public key and its source
addresses. Set `SYSOP_NODE_NAME`, `SYSOP_NODE_PUBLIC_KEY_FILE` and
`SYSOP_NODE_TAILNET_IP` to those verified local inputs, then approve on the hub:

```bash
ssh-keygen -lf "$SYSOP_NODE_PUBLIC_KEY_FILE"
sudo python3 /usr/local/lib/sysop-w0rkfl0w/mesh-registry.py approve --node "$SYSOP_NODE_NAME" --public-key-file "$SYSOP_NODE_PUBLIC_KEY_FILE" --source "$SYSOP_NODE_TAILNET_IP"
```

Repeat `--source` to include the verified IPv6 address. Configure that fingerprint
independently in each importing node's `SYSOP_APPROVED_KEY_FINGERPRINTS` mapping
and put the intended node names in `SYSOP_APPROVED_PEERS`. Use explicit OpenSSH
mode with the configured listener and pinned server keys before importing:

```bash
bash scripts/ts-mesh-bootstrap.sh --env /absolute/path/to/.env --apply --import-approved-keys
```

Revoke registry approval on the hub and remove existing managed grants on the
relevant destination. Removing local grants works offline and preserves unmanaged
entries:

```bash
sudo python3 /usr/local/lib/sysop-w0rkfl0w/mesh-registry.py revoke --node "$SYSOP_NODE_NAME"
bash scripts/ts-mesh-bootstrap.sh --env /absolute/path/to/.env --apply --remove-managed-keys
```

The removal command removes all entries managed by this helper on the current
Unix account. For selective removal, update the approved-peer selection and
resynchronise the intended remaining grants.

## Ephemeral workloads

An ephemeral flag in a local config does not make a node ephemeral. Use an
ephemeral auth key or the documented daemon state option. A one-shot bootstrap
must not log out on successful exit and thereby disconnect the newly prepared
node. Cleanup belongs around the lifetime of the workload and only logs out a
node that this invocation joined. Never log out an existing personal or shared
machine as incidental cleanup.

## Client and interactive use

Generated aliases are ordinary SSH client configuration. Inspect them with
`ssh -G <alias>` and validate an actual login before configuring a remote runner.
Codex and Hermes client support depends on their versions and own configuration.
Do not call alias generation a tested native integration.

Mosh requires its server binary and suitable UDP policy on the destination. tmux
requires tmux there. Neither is installed or started by a static skill package.
Keep interactive `RequestTTY` and session hooks out of non-interactive runner
aliases unless a specific client requires them.

## Primary references

- [Tailscale SSH](https://tailscale.com/docs/features/tailscale-ssh)
- [Ephemeral nodes](https://tailscale.com/docs/features/ephemeral-nodes)
- [Tailscale up](https://tailscale.com/docs/reference/tailscale-cli/up)
- [Tailnet policy syntax](https://tailscale.com/docs/reference/syntax/policy-file)
- [OpenSSH client manual](https://man.openbsd.org/ssh)
- [OpenSSH client configuration](https://man.openbsd.org/ssh_config)

