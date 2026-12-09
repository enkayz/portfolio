#!/usr/bin/env bash
# Inspect by default; change the selected node only with --apply.
set -euo pipefail
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec python3 "${SCRIPT_DIR}/sysop_runtime.py" mesh "$@"
