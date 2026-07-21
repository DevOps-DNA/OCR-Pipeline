#!/usr/bin/env bash
# One-time local setup for the prod/ OCR pipeline on macOS.
# Mirrors deploy/setup.sh (Linux server) but for a dev Mac: installs Python 3.11
# via Homebrew, builds a venv, installs the prod requirements, and warms the
# PaddleOCR models. Safe to re-run (idempotent-ish).
#
#   bash setup-mac.sh
#
# After it finishes:
#   source .venv/bin/activate
#   python -m prod.run --type PO --no-review     # smoke test (PO is the fast type)
#   python -m prod.server                        # http://localhost:8000/
#
# Paths: config.py and db_check.py now auto-detect the dataset + DB CSV relative
# to this repo, so no DN_PROJECT_ROOT / DN_DB_CSV env vars are needed on this Mac.
set -euo pipefail
cd "$(dirname "$0")"

echo "==> Checking Homebrew"
if ! command -v brew >/dev/null 2>&1; then
  echo "Homebrew not found. Install it first:"
  echo '  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'
  exit 1
fi

echo "==> Installing Python 3.11 (PaddleOCR is pinned to 3.11)"
brew list python@3.11 >/dev/null 2>&1 || brew install python@3.11
PY311="$(brew --prefix python@3.11)/bin/python3.11"
"$PY311" --version

# prod/ uses PaddleOCR + pypdfium2 only — NOT tesseract/poppler. They are listed
# here only because the legacy Streamlit app (app.py / core/) still uses them; the
# production pipeline does not need them.
echo "==> (optional) Tesseract + Poppler for the legacy app.py prototype"
brew list tesseract  >/dev/null 2>&1 || brew install tesseract  || true
brew list poppler    >/dev/null 2>&1 || brew install poppler    || true

echo "==> Creating venv (.venv) with Python 3.11"
rm -rf .venv
"$PY311" -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip

echo "==> Installing production requirements (paddlepaddle, paddleocr, ...)"
pip install -r requirements-prod.txt

echo "==> Warming up PaddleOCR models (one-time det/rec/cls download)"
python -m prod.warmup

echo
echo "Setup complete. Next:"
echo "  source .venv/bin/activate"
echo "  python -m prod.run --type PO --no-review     # fast smoke test"
echo "  python -m prod.run --all                     # POD + PI + PO (RAM-bounded)"
echo "  python -m prod.server                        # review UI on :8000"
