#!/usr/bin/env bash
# Provision the SMALL always-on review box on Hetzner and wrap its IP with DuckDNS.
#
# This is the cheap half of the two-box plan: it serves ONLY the review UI
# (prod.server + the built React dist/ behind nginx). NO PaddleOCR — the server
# just renders document images (pypdfium2 + Pillow) and does DB-lookup validation,
# so a 4GB box is plenty. OCR runs separately on the 16GB box (ephemeral_ocr.sh).
#
# Unlike ephemeral_ocr.sh this box is PERSISTENT — it stays up to serve reviewers.
# It is auto-deleted ONLY if setup fails before completing (so a half-built box
# never sits there billing).
#
# PREREQUISITES:
#   1. hcloud CLI + HCLOUD_TOKEN (same as ephemeral_ocr.sh).
#   2. SSH key uploaded to Hetzner (--ssh-key NAME) + matching private key local.
#   3. A DuckDNS account (sign in at duckdns.org with Google/GitHub):
#        - create a subdomain, e.g.  dnreview   -> dnreview.duckdns.org
#        - copy your DuckDNS token from the top of the page
#
# RUN (from your own terminal — the agent is exfiltration-blocked from uploading
# the private dataset to a new box):
#   export HCLOUD_TOKEN="..."
#   deploy/deploy_frontend.sh --ssh-key dn-ocr-mac \
#       --duckdns-domain dnreview --duckdns-token <DUCKDNS_TOKEN> \
#       --email you@example.com
#
#   # skip TLS (plain http, internal/LAN demo only):
#   deploy/deploy_frontend.sh ... --no-tls
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"                  # my-python-app/
DATA_DIR="$(cd "$APP_DIR/.." && pwd)"                    # holds BabyDataset * folders
DB_CSV="$(cd "$DATA_DIR/.." && pwd)/Project 1/DN docs - List Of  3 Files (POD, Order (from Hospital), Purchase).csv"

SSH_KEY_NAME=""
DUCKDNS_DOMAIN=""        # just the label, e.g. "dnreview" (we append .duckdns.org)
DUCKDNS_TOKEN=""
EMAIL=""                 # for Let's Encrypt expiry notices (optional)
SHEET_WEBHOOK=""         # DN_SHEET_WEBHOOK: Apps Script /exec URL for "Push to Server"
SERVER_NAME="dn-review"
SERVER_TYPE="cx23"       # 2 vCPU / 4 GB x86 — review + queue-only uploads (NO on-box OCR,
                         # so no paddle needed). Uploads are OCR'd later on the 16GB box.
IMAGE="ubuntu-24.04"
LOCATION="nbg1"
SSH_KEY_PATH="$HOME/.ssh/id_ed25519"
USE_TLS=1

usage() { grep '^#' "$0" | sed 's/^# \{0,1\}//'; exit 1; }
while [[ $# -gt 0 ]]; do
  case "$1" in
    --ssh-key)        SSH_KEY_NAME="$2"; shift 2;;
    --duckdns-domain) DUCKDNS_DOMAIN="$2"; shift 2;;
    --duckdns-token)  DUCKDNS_TOKEN="$2"; shift 2;;
    --email)          EMAIL="$2"; shift 2;;
    --sheet-webhook)  SHEET_WEBHOOK="$2"; shift 2;;
    --server-name)    SERVER_NAME="$2"; shift 2;;
    --server-type)    SERVER_TYPE="$2"; shift 2;;
    --location)       LOCATION="$2"; shift 2;;
    --ssh-key-path)   SSH_KEY_PATH="$2"; shift 2;;
    --no-tls)         USE_TLS=0; shift;;
    -h|--help)        usage;;
    *) echo "Unknown arg: $1" >&2; usage;;
  esac
done

[[ -n "${HCLOUD_TOKEN:-}" ]] || { echo "Set HCLOUD_TOKEN first." >&2; exit 1; }
[[ -n "$SSH_KEY_NAME" ]]     || { echo "--ssh-key <name> required." >&2; exit 1; }
[[ -n "$DUCKDNS_DOMAIN" ]]   || { echo "--duckdns-domain <label> required (e.g. dnreview)." >&2; exit 1; }
[[ -n "$DUCKDNS_TOKEN" ]]    || { echo "--duckdns-token <token> required." >&2; exit 1; }
command -v hcloud >/dev/null || { echo "hcloud CLI not found." >&2; exit 1; }
FQDN="${DUCKDNS_DOMAIN}.duckdns.org"
# Auth is handled by the APP now (per-user login + signed-cookie sessions), so the
# old nginx single-password gate is gone. Reviewers are created with
# `python -m prod.auth adduser <name>` on the box (printed at the end).

KNOWN_HOSTS="$(mktemp -t dn_known_hosts.XXXXXX)"
SSH_OPTS=(-o StrictHostKeyChecking=no -o "UserKnownHostsFile=$KNOWN_HOSTS"
          -o ConnectTimeout=15 -i "$SSH_KEY_PATH")

SUCCESS=0
cleanup() {
  if [[ "$SUCCESS" -ne 1 && "${CREATED:-0}" -eq 1 ]]; then
    echo "Setup did not complete — deleting $SERVER_NAME so it doesn't bill..." >&2
    hcloud server delete "$SERVER_NAME" >/dev/null 2>&1 || true
  fi
  rm -f "$KNOWN_HOSTS"
}
trap cleanup EXIT INT TERM

wait_ssh_ready() {
  local ip="$1"; echo "Waiting for SSH on $ip ..."
  for _ in $(seq 1 60); do
    if ssh "${SSH_OPTS[@]}" -o BatchMode=yes "root@$ip" "echo READY" 2>/dev/null | grep -q READY; then
      echo "SSH ready."; return 0; fi
    sleep 5
  done
  echo "SSH never became ready on $ip." >&2; exit 1
}

CREATED=0
echo "Creating $SERVER_TYPE ($IMAGE) in $LOCATION ..."
hcloud server create --name "$SERVER_NAME" --type "$SERVER_TYPE" --image "$IMAGE" \
  --location "$LOCATION" --ssh-key "$SSH_KEY_NAME" >/dev/null
CREATED=1
IP="$(hcloud server ip "$SERVER_NAME")"
echo "Box up at $IP"

# Point DuckDNS at the box IP FIRST so DNS is propagating while we install.
echo "Updating DuckDNS: $FQDN -> $IP"
curl -s "https://www.duckdns.org/update?domains=${DUCKDNS_DOMAIN}&token=${DUCKDNS_TOKEN}&ip=${IP}" | grep -q OK \
  && echo "  DuckDNS OK" || { echo "DuckDNS update failed (check token/domain)." >&2; exit 1; }

wait_ssh_ready "$IP"
R="root@$IP"

echo "Installing deps (python3.11, nginx, certbot — NO paddle) ..."
ssh "${SSH_OPTS[@]}" "$R" bash -s <<'REMOTE'
set -e
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq software-properties-common nginx apache2-utils >/dev/null
add-apt-repository -y ppa:deadsnakes/ppa >/dev/null
apt-get update -qq
apt-get install -y -qq python3.11 python3.11-venv >/dev/null
mkdir -p /opt/dn/app/my-python-app /opt/dn/data
python3.11 -m venv /opt/dn/venv
/opt/dn/venv/bin/pip install -q --upgrade pip
# review server deps ONLY — image render (pypdfium2+pillow) + stdlib. NO paddle:
# uploads are queued (saved + logged), not OCR'd here. Keeps the box small/cheap.
/opt/dn/venv/bin/pip install -q pypdfium2 pillow
id dn >/dev/null 2>&1 || useradd --system --home /opt/dn dn
echo "DEPS_OK"
REMOTE

echo "Uploading review app + data + built frontend ..."
scp "${SSH_OPTS[@]}" -r "$APP_DIR/prod"          "$R:/opt/dn/app/my-python-app/prod"
scp "${SSH_OPTS[@]}" "$APP_DIR/requirements-prod.txt" "$R:/opt/dn/app/my-python-app/requirements-prod.txt"  # daily_ocr.sh installs this on the ephemeral OCR box
scp "${SSH_OPTS[@]}" -r "$APP_DIR/react-prototype/dist" "$R:/opt/dn/app/my-python-app/dist"
scp "${SSH_OPTS[@]}" "$APP_DIR"/prod_results_*.csv          "$R:/opt/dn/data/"
scp "${SSH_OPTS[@]}" "$APP_DIR"/prod_results_*.manifest.json "$R:/opt/dn/data/" 2>/dev/null || true
scp "${SSH_OPTS[@]}" "$DB_CSV" "$R:/opt/dn/data/db.csv"
for t in "BabyDataset POD" "BabyDataset PI" "BabyDataset PO"; do
  scp "${SSH_OPTS[@]}" -r "$DATA_DIR/$t" "$R:/opt/dn/data/"
done
# The CSVs the server reads live next to prod/ (APP_DIR). DN_PROJECT_ROOT points
# the datasets at /opt/dn/data; copy the CSVs there too so the server finds them.
ssh "${SSH_OPTS[@]}" "$R" "cp /opt/dn/data/prod_results_*.csv /opt/dn/app/my-python-app/ 2>/dev/null; \
                           cp /opt/dn/data/prod_results_*.manifest.json /opt/dn/app/my-python-app/ 2>/dev/null; chown -R dn:dn /opt/dn; \
                           chmod o+x /opt/dn /opt/dn/app /opt/dn/app/my-python-app; \
                           chmod -R o+rX /opt/dn/app/my-python-app/dist"   # scp lands files 700; nginx (www-data) must read dist

echo "Installing systemd service (review API on 127.0.0.1:8000) ..."
ssh "${SSH_OPTS[@]}" "$R" bash -s -- "$SHEET_WEBHOOK" <<'REMOTE'
set -e
SHEET_WEBHOOK="$1"
cat >/etc/systemd/system/dn-review.service <<UNIT
[Unit]
Description=DN review API (prod.server)
After=network.target
[Service]
Type=simple
User=dn
WorkingDirectory=/opt/dn/app/my-python-app
Environment=DN_PROJECT_ROOT=/opt/dn/data
Environment=DN_DB_CSV=/opt/dn/data/db.csv
Environment=DN_USERS=/opt/dn/data/users.json
Environment=DN_PROGRESS=/opt/dn/data/progress
Environment=DN_UPLOADS=/opt/dn/data/uploads
Environment=DN_SESSION_SECRET_FILE=/opt/dn/data/.session_secret
Environment=DN_SHEET_WEBHOOK=${SHEET_WEBHOOK}
Environment=DN_HOST=127.0.0.1
Environment=DN_PORT=8000
Environment=DN_CORS_ORIGIN=
ExecStart=/opt/dn/venv/bin/python -m prod.server
Restart=on-failure
RestartSec=3
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now dn-review
echo "SERVICE_OK"
REMOTE

echo "Seeding default admin (admin / Dna@2026) if no users exist ..."
ssh "${SSH_OPTS[@]}" "$R" bash -s <<'REMOTE'
set -e
cd /opt/dn/app/my-python-app
sudo -u dn env HOME=/opt/dn DN_USERS=/opt/dn/data/users.json /opt/dn/venv/bin/python - <<'PY'
from prod import auth
if not auth.list_users():
    auth.add_user('admin', 'admin', admin=True); print('seeded admin / admin — CHANGE IT immediately after first login')
else:
    print('users already exist — skipped seed')
PY
chown dn:dn /opt/dn/data/users.json 2>/dev/null || true
REMOTE

echo "Configuring nginx (serve dist + proxy /api,/img) for $FQDN ..."
ssh "${SSH_OPTS[@]}" "$R" bash -s -- "$FQDN" <<'REMOTE'
set -e
FQDN="$1"
# No nginx basic-auth: the app enforces per-user login + 9am-expiring sessions.
cat >/etc/nginx/sites-available/dn <<CONF
server {
    listen 80;
    server_name ${FQDN};
    root /opt/dn/app/my-python-app/dist;
    index index.html;
    client_max_body_size 25m;
    location /api/ { proxy_pass http://127.0.0.1:8000; proxy_read_timeout 120s; }
    location /img/ { proxy_pass http://127.0.0.1:8000; proxy_read_timeout 120s; proxy_buffering off; }
    location / { try_files \$uri /index.html; }
}
CONF
ln -sf /etc/nginx/sites-available/dn /etc/nginx/sites-enabled/dn
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx
echo "NGINX_OK"
REMOTE

if [[ "$USE_TLS" -eq 1 ]]; then
  echo "Getting HTTPS cert for $FQDN (Let's Encrypt) ..."
  sleep 20   # let DuckDNS A-record propagate before the ACME challenge
  EMAIL_ARG=$([[ -n "$EMAIL" ]] && echo "-m $EMAIL" || echo "--register-unsafely-without-email")
  ssh "${SSH_OPTS[@]}" "$R" "DEBIAN_FRONTEND=noninteractive apt-get install -y -qq certbot python3-certbot-nginx >/dev/null && \
    certbot --nginx -d '$FQDN' --non-interactive --agree-tos $EMAIL_ARG --redirect" \
    && echo "  TLS OK" || echo "  TLS step failed — site still works on http://$FQDN (re-run certbot manually)."
fi

echo "Setting up the daily-OCR scheduler (cron 02:00, CACHED) ..."
ssh "${SSH_OPTS[@]}" "$R" "mkdir -p /opt/dn/app/my-python-app/deploy"
scp "${SSH_OPTS[@]}" "$SCRIPT_DIR/daily_ocr.sh" "$R:/opt/dn/app/my-python-app/deploy/daily_ocr.sh"
ssh "${SSH_OPTS[@]}" "$R" bash -s <<'REMOTE'
set -e
mkdir -p /opt/dn/secrets && chmod 700 /opt/dn/secrets
chmod +x /opt/dn/app/my-python-app/deploy/daily_ocr.sh
# hcloud CLI on the box (spins the ephemeral 16GB OCR box)
command -v hcloud >/dev/null || curl -fsSL \
  https://github.com/hetznercloud/cli/releases/download/v1.65.0/hcloud-linux-amd64.tar.gz \
  | tar -xz -C /usr/local/bin hcloud
# cron: 02:00 daily, CACHED (only new uploads OCR)
( crontab -l 2>/dev/null | grep -v daily_ocr.sh; \
  echo "0 2 * * * /opt/dn/app/my-python-app/deploy/daily_ocr.sh" ) | crontab -
echo "SCHED_OK"
REMOTE

SUCCESS=1
trap - EXIT INT TERM
rm -f "$KNOWN_HOSTS"
SCHEME=$([[ "$USE_TLS" -eq 1 ]] && echo https || echo http)
echo
echo "=================================================================="
echo "DONE. Review UI is live at:  ${SCHEME}://${FQDN}"
echo "  CREATE REVIEWERS (app login):"
echo "    ssh -i <key> root@$IP \"cd /opt/dn/app/my-python-app && sudo -u dn HOME=/opt/dn \\"
echo "      DN_USERS=/opt/dn/data/users.json /opt/dn/venv/bin/python -m prod.auth adduser <name>\""
[[ -n "$SHEET_WEBHOOK" ]] && echo "  Sheet webhook: SET" || echo "  Sheet webhook: NOT set (pass --sheet-webhook to enable Push to Server)"
echo "  DAILY OCR scheduler — finish on the box (so 09:00/admin Run-OCR works):"
echo "    1) put your Hetzner token:  ssh root@$IP 'install -m600 /dev/stdin /opt/dn/secrets/hcloud_token' <<< 'YOUR_TOKEN'"
echo "    2) put an SSH key for the OCR box: scp ~/.ssh/id_ed25519 root@$IP:/opt/dn/secrets/  (chmod 600)"
echo "    3) register that pubkey in Hetzner as 'dn-ocr-box' (hcloud ssh-key create)"
echo "  box:        $SERVER_NAME ($SERVER_TYPE) @ $IP  (PERSISTENT — still billing)"
echo "  delete it:  hcloud server delete $SERVER_NAME"
echo "  re-deploy data later: scp new prod_results_*.csv + db.csv to /opt/dn/data and"
echo "                        'cp /opt/dn/data/prod_results_*.csv /opt/dn/app/my-python-app/'"
echo "=================================================================="
