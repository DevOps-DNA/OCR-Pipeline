#!/usr/bin/env bash
# Daily OCR run — RUNS ON THE 4GB REVIEW BOX (cron at 02:00, or admin "Run OCR").
#
# Spins an ephemeral 16GB box, OCRs the dataset (incl. new uploads sitting in
# /opt/dn/data/BabyDataset *), copies results + cache back, deletes the 16GB box.
#
# CACHED by default (carries prod_cache.json both ways → only NEW uploads actually
# OCR; finished docs are content-hash cache hits → fast + cheap). --fresh wipes the
# cache and re-OCRs everything.
#
# SECRETS on this box (root-only, 600):
#   /opt/dn/secrets/hcloud_token   <- Hetzner read/write API token
#   /opt/dn/secrets/id_ed25519     <- SSH key; its pubkey registered in Hetzner as $SSH_KEY_NAME
#
#   bash daily_ocr.sh            # cached (default)
#   bash daily_ocr.sh --fresh   # full re-OCR
set -euo pipefail

FRESH=0
[[ "${1:-}" == "--fresh" ]] && FRESH=1

DATA=/opt/dn/data
APP=/opt/dn/app/my-python-app
SEC=/opt/dn/secrets
SSH_KEY_NAME="${DN_OCR_SSH_KEY:-dn-ocr-box}"
SERVER_NAME="dn-ocr-daily"
SERVER_TYPE="${DN_OCR_SERVER_TYPE:-ccx23}"     # 16GB dedicated
IMAGE="ubuntu-24.04"
LOCATION="${DN_OCR_LOCATION:-nbg1}"
TIMEOUT="${DN_OCR_TIMEOUT:-600}"
LOG=/opt/dn/data/daily_ocr.log

exec >>"$LOG" 2>&1
echo "==== $(date -Is) daily_ocr start (fresh=$FRESH) ===="

export HCLOUD_TOKEN="$(cat "$SEC/hcloud_token")"
KEY="$SEC/id_ed25519"
# UserKnownHostsFile=/dev/null: ephemeral boxes recycle IPs, so an old host key
# for the same IP would trip "HOST KEY CHANGED" and block SSH. Never persist them.
SSH_OPTS=(-o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=15 -i "$KEY")
command -v hcloud >/dev/null || { echo "hcloud missing"; exit 1; }

CREATED=0
cleanup() {
  if [[ "$CREATED" -eq 1 ]]; then
    echo "deleting $SERVER_NAME"; hcloud server delete "$SERVER_NAME" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT INT TERM

# don't stack runs (cron + manual)
if hcloud server describe "$SERVER_NAME" >/dev/null 2>&1; then
  echo "a $SERVER_NAME already exists — abort (run in progress)"; CREATED=0; exit 0
fi

echo "create $SERVER_TYPE"
hcloud server create --name "$SERVER_NAME" --type "$SERVER_TYPE" --image "$IMAGE" \
  --location "$LOCATION" --ssh-key "$SSH_KEY_NAME" >/dev/null
CREATED=1
IP="$(hcloud server ip "$SERVER_NAME")"; R="root@$IP"
echo "box $IP — waiting ssh"
for _ in $(seq 1 60); do ssh "${SSH_OPTS[@]}" -o BatchMode=yes "$R" true 2>/dev/null && break; sleep 5; done

echo "install deps"
ssh "${SSH_OPTS[@]}" "$R" bash -s <<'REMOTE'
set -e; export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq software-properties-common poppler-utils libgl1 libglib2.0-0 libgomp1 >/dev/null
add-apt-repository -y ppa:deadsnakes/ppa >/dev/null; apt-get update -qq
apt-get install -y -qq python3.11 python3.11-venv >/dev/null
mkdir -p /opt/dn/app/my-python-app /opt/dn/data
python3.11 -m venv /opt/dn/venv; /opt/dn/venv/bin/pip install -q --upgrade pip
REMOTE

echo "upload code + data + cache"
scp "${SSH_OPTS[@]}" -r "$APP/prod" "$R:/opt/dn/app/my-python-app/prod"
scp "${SSH_OPTS[@]}" "$APP/requirements-prod.txt" "$R:/opt/dn/app/my-python-app/"
scp "${SSH_OPTS[@]}" "$DATA/db.csv" "$R:/opt/dn/data/db.csv"
for t in "BabyDataset POD" "BabyDataset PI" "BabyDataset PO"; do
  scp "${SSH_OPTS[@]}" -r "$DATA/$t" "$R:/opt/dn/data/"
done
# carry the cache unless --fresh
if [[ "$FRESH" -eq 0 && -f "$DATA/prod_cache.json" ]]; then
  scp "${SSH_OPTS[@]}" "$DATA/prod_cache.json" "$R:/opt/dn/app/my-python-app/prod_cache.json"
  echo "cache carried in ($(wc -c <"$DATA/prod_cache.json") bytes)"
fi

ssh "${SSH_OPTS[@]}" "$R" "/opt/dn/venv/bin/pip install -q -r /opt/dn/app/my-python-app/requirements-prod.txt"
ssh "${SSH_OPTS[@]}" "$R" "cd /opt/dn/app/my-python-app && /opt/dn/venv/bin/python -m prod.warmup"

echo "OCR --all (fresh=$FRESH)"
ssh "${SSH_OPTS[@]}" "$R" bash -s <<REMOTE
set -e; cd /opt/dn/app/my-python-app
[[ "$FRESH" -eq 1 ]] && rm -f prod_cache.json
export DN_PROJECT_ROOT=/opt/dn/data DN_DB_CSV=/opt/dn/data/db.csv
/opt/dn/venv/bin/python -m prod.run --all --no-review --timeout $TIMEOUT
REMOTE

echo "pull results + updated cache back"
scp "${SSH_OPTS[@]}" "$R:/opt/dn/app/my-python-app/prod_results_*.csv" "$APP/" || true
scp "${SSH_OPTS[@]}" "$R:/opt/dn/app/my-python-app/prod_results_*.manifest.json" "$APP/" || true
scp "${SSH_OPTS[@]}" "$R:/opt/dn/app/my-python-app/prod_cache.json" "$DATA/prod_cache.json" || true
chown dn:dn "$APP"/prod_results_*.csv "$DATA/prod_cache.json" 2>/dev/null || true

# mark today's uploads OCR'd
/opt/dn/venv/bin/python - <<'PY' 2>/dev/null || true
import json, glob, os
for f in glob.glob('/opt/dn/data/uploads/*.json'):
    try:
        d = json.load(open(f))
        for r in d: r['status'] = 'OCR’d'
        json.dump(d, open(f, 'w'), indent=2)
    except Exception: pass
PY

echo "==== $(date -Is) daily_ocr done ===="
