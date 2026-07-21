#!/usr/bin/env bash
# Ephemeral OCR run on Hetzner Cloud — macOS/Linux bash port of ephemeral_ocr.ps1.
#
# Creates a box -> uploads code+data -> runs `prod.run --all` (FRESH, no cache)
# -> pulls the result CSVs back -> ALWAYS DELETES THE BOX (even on error/Ctrl+C,
# via a trap). The Hetzner API token stays on YOUR machine, never on the box.
#
# PREREQUISITES (one-time):
#   1. hcloud CLI on PATH:            brew install hcloud
#   2. Hetzner console -> Security -> API Tokens -> a READ/WRITE token.
#   3. Your SSH public key uploaded in Hetzner -> Security -> SSH Keys (note its
#      name); matching private key present locally (default ~/.ssh/id_ed25519).
#   4. Locally: this repo, the BabyDataset folders, and the db.csv export.
#
# RUN:
#   export HCLOUD_TOKEN="<token>"
#   deploy/ephemeral_ocr.sh --ssh-key dn-ocr            # uses repo-relative defaults
#   deploy/ephemeral_ocr.sh --ssh-key dn-ocr --limit 5 --ocr-workers 1
#
set -euo pipefail

# ---- defaults (paths auto-resolve relative to this repo) --------------------
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"                  # my-python-app/
DATA_DIR="$(cd "$APP_DIR/.." && pwd)"                    # holds BabyDataset * folders
DB_CSV="$(cd "$DATA_DIR/.." && pwd)/Project 1/DN docs - List Of  3 Files (POD, Order (from Hospital), Purchase).csv"

SSH_KEY_NAME=""
SERVER_NAME="dn-ocr-ephemeral"
SERVER_TYPE="ccx23"                                      # 4 dedicated vCPU / 16 GB
IMAGE="ubuntu-24.04"
LOCATION="nbg1"                                          # Nuremberg (EU)
SSH_KEY_PATH="$HOME/.ssh/id_ed25519"
TIMEOUT_SEC=600
LIMIT=0                                                  # 0 = all files
OCR_WORKERS=0                                            # 0 = auto (RAM-based); 1 = serial
KEEP_BOX=0                                               # debug: skip auto-delete

usage() { grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 1; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --ssh-key)      SSH_KEY_NAME="$2"; shift 2;;
    --app-dir)      APP_DIR="$2"; shift 2;;
    --data-dir)     DATA_DIR="$2"; shift 2;;
    --db-csv)       DB_CSV="$2"; shift 2;;
    --server-name)  SERVER_NAME="$2"; shift 2;;
    --server-type)  SERVER_TYPE="$2"; shift 2;;
    --location)     LOCATION="$2"; shift 2;;
    --ssh-key-path) SSH_KEY_PATH="$2"; shift 2;;
    --timeout)      TIMEOUT_SEC="$2"; shift 2;;
    --limit)        LIMIT="$2"; shift 2;;
    --ocr-workers)  OCR_WORKERS="$2"; shift 2;;
    --keep-box)     KEEP_BOX=1; shift;;
    -h|--help)      usage;;
    *) echo "Unknown arg: $1" >&2; usage;;
  esac
done

[[ -n "${HCLOUD_TOKEN:-}" ]] || { echo "Set HCLOUD_TOKEN first (Hetzner read/write API token)." >&2; exit 1; }
[[ -n "$SSH_KEY_NAME" ]]     || { echo "--ssh-key <name> is required (the key name in Hetzner)." >&2; exit 1; }
command -v hcloud >/dev/null || { echo "hcloud CLI not found (brew install hcloud)." >&2; exit 1; }

# Throwaway known_hosts so a reused IP with a new host key never prompts/mismatches.
KNOWN_HOSTS="$(mktemp -t dn_known_hosts.XXXXXX)"
SSH_OPTS=(-o StrictHostKeyChecking=no -o "UserKnownHostsFile=$KNOWN_HOSTS"
          -o ConnectTimeout=15 -i "$SSH_KEY_PATH")

CREATED=0
cleanup() {
  if [[ "$CREATED" -eq 1 && "$KEEP_BOX" -eq 0 ]]; then
    echo "Destroying $SERVER_NAME (ephemeral teardown) ..."
    hcloud server delete "$SERVER_NAME" >/dev/null 2>&1 || true
    echo "Box deleted. Billing stopped."
  elif [[ "$KEEP_BOX" -eq 1 ]]; then
    echo "KeepBox set — server LEFT RUNNING (still billing). Delete with: hcloud server delete $SERVER_NAME"
  fi
  rm -f "$KNOWN_HOSTS"
}
trap cleanup EXIT INT TERM

wait_ssh_ready() {
  local ip="$1"
  echo "Waiting for SSH auth on $ip ..."
  for _ in $(seq 1 60); do
    if ssh "${SSH_OPTS[@]}" -o BatchMode=yes "root@$ip" "echo READY" 2>/dev/null | grep -q READY; then
      echo "SSH ready."; return 0
    fi
    sleep 5
  done
  echo "SSH auth never became ready on $ip after ~5 min." >&2; exit 1
}

echo "Creating $SERVER_TYPE ($IMAGE) in $LOCATION ..."
hcloud server create --name "$SERVER_NAME" --type "$SERVER_TYPE" --image "$IMAGE" \
  --location "$LOCATION" --ssh-key "$SSH_KEY_NAME" >/dev/null
CREATED=1
IP="$(hcloud server ip "$SERVER_NAME")"
echo "Server up at $IP"
wait_ssh_ready "$IP"
R="root@$IP"

echo "Installing deps ..."
# Ubuntu 24.04 ships Python 3.12; the project is pinned to 3.11 (paddle verified
# there), so pull 3.11 from the deadsnakes PPA. libgl1/libglib2.0-0/libgomp1 are
# the apt deps PaddleOCR's opencv needs headless.
ssh "${SSH_OPTS[@]}" "$R" bash -s <<'REMOTE'
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq software-properties-common poppler-utils libgl1 libglib2.0-0 libgomp1 >/dev/null
add-apt-repository -y ppa:deadsnakes/ppa >/dev/null
apt-get update -qq
apt-get install -y -qq python3.11 python3.11-venv >/dev/null
mkdir -p /opt/dn/app/my-python-app /opt/dn/data
python3.11 -m venv /opt/dn/venv
/opt/dn/venv/bin/pip install -q --upgrade pip
echo "DEPS_OK"
REMOTE

echo "Uploading code + data (the slow part) ..."
scp "${SSH_OPTS[@]}" -r "$APP_DIR/prod" "$R:/opt/dn/app/my-python-app/prod"
scp "${SSH_OPTS[@]}" "$APP_DIR/requirements-prod.txt" "$R:/opt/dn/app/my-python-app/"
scp "${SSH_OPTS[@]}" "$DB_CSV" "$R:/opt/dn/data/db.csv"
for t in "BabyDataset POD" "BabyDataset PI" "BabyDataset PO"; do
  scp "${SSH_OPTS[@]}" -r "$DATA_DIR/$t" "$R:/opt/dn/data/"
done

echo "Installing prod requirements (paddle, etc.) ..."
ssh "${SSH_OPTS[@]}" "$R" "/opt/dn/venv/bin/pip install -q -r /opt/dn/app/my-python-app/requirements-prod.txt && echo PIP_OK"

echo "Warming up PaddleOCR models (one-time download) ..."
ssh "${SSH_OPTS[@]}" "$R" "cd /opt/dn/app/my-python-app && /opt/dn/venv/bin/python -m prod.warmup"

LIMIT_ARG=""; [[ "$LIMIT" -gt 0 ]] && LIMIT_ARG="--limit $LIMIT"
WORKERS_ARG=""; [[ "$OCR_WORKERS" -gt 0 ]] && WORKERS_ARG="--ocr-workers $OCR_WORKERS"
echo "Running OCR on all three types (FRESH, no cache) $LIMIT_ARG $WORKERS_ARG ..."
ssh "${SSH_OPTS[@]}" "$R" bash -s <<REMOTE
set -e
cd /opt/dn/app/my-python-app
rm -f prod_cache.json
export DN_PROJECT_ROOT=/opt/dn/data DN_DB_CSV=/opt/dn/data/db.csv DN_TESSERACT_CMD=tesseract
/opt/dn/venv/bin/python -m prod.run --all --no-review --timeout $TIMEOUT_SEC $LIMIT_ARG $WORKERS_ARG
REMOTE

echo "Pulling results back ..."
STAMP="$(date +%Y%m%d-%H%M%S)"
DEST="$APP_DIR/hetzner_results_$STAMP"
mkdir -p "$DEST"
scp "${SSH_OPTS[@]}" "$R:/opt/dn/app/my-python-app/prod_results_*.csv" "$DEST/" || true
scp "${SSH_OPTS[@]}" "$R:/opt/dn/app/my-python-app/prod_results_*.manifest.json" "$DEST/" || true
echo "Results saved to $DEST"
