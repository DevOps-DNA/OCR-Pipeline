#!/usr/bin/env bash
# Run the OCR pipeline on an Apple-Silicon Mac via the x86_64 / Rosetta venv.
#
# WHY: the native arm64 PaddlePaddle 2.6.2 wheel imports but SEGFAULTs on the
# first inference (see VERIFICATION.md). The x86_64 wheel under Rosetta 2 works
# (verified: POD scans extract correctly, ~20s/image — slower than native Linux
# but fine for local smoke tests). The .venv-x86 venv was built from an x86_64
# CPython 3.11; this wrapper just pins execution to Rosetta and forwards args.
#
#   ./ocr-mac.sh --type POD --limit 3 --no-review     # quick OCR smoke
#   ./ocr-mac.sh --type PO                             # full PO (mostly text-layer)
#   ./ocr-mac.sh --all --limit 2                       # all three, RAM-bounded
#
# One-time setup (already done on this box; re-run if .venv-x86 is missing):
#   softwareupdate --install-rosetta --agree-to-license
#   ~/.local/bin/uv python install cpython-3.11-macos-x86_64
#   ~/.local/bin/uv venv --python "$HOME/.local/share/uv/python/cpython-3.11-macos-x86_64-none/bin/python3.11" .venv-x86
#   ~/.local/bin/uv pip install --python .venv-x86/bin/python -r requirements-prod.txt
#
# For real batch volume use the Linux box (deploy/ephemeral_ocr.sh) — Rosetta is
# emulation and ~3-4x slower than native. This is for local testing only.
set -euo pipefail
cd "$(dirname "$0")"

VENV=".venv-x86/bin/python"
if [[ ! -x "$VENV" ]]; then
  echo "Missing $VENV — build the x86 venv first (see the setup block in this script)." >&2
  exit 1
fi
# caffeinate -i -s: block idle + system sleep for the whole run (a long Rosetta
# OCR batch once died when the laptop slept). NOTE: this does NOT defeat
# CLOSING THE LID on a MacBook — keep the lid open (or plugged in + clamshell
# settings) for an unattended multi-hour batch. The pipeline now also checkpoints
# the cache per file, so even a lid-close only costs the file in flight.
exec caffeinate -i -s arch -x86_64 "$VENV" -m prod.run "$@"
