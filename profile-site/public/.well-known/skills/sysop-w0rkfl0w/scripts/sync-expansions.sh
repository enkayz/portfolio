#!/usr/bin/env bash
# Download reviewed Markdown expansions into an atomic local cache.
set -euo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "${SCRIPT_DIR}/sysop_runtime.py" sync "$@"
