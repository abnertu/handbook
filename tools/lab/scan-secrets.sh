#!/usr/bin/env bash
# Mask credentials on stdin (mask), or scan files and directories for them (scan).
# Transcripts get a ledger row from run-page.py; verdict.py rejects a transcript without one.
set -euo pipefail
exec python3 "$(dirname "${BASH_SOURCE[0]}")/labscan.py" "$@"
