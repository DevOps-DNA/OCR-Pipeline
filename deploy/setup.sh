#!/usr/bin/env bash
# One-time provisioning for a fresh Ubuntu 24.04 Hetzner box.
# Assumes the repo is at /opt/dn/app and data at /opt/dn/data.
set -euo pipefail

APP=/opt/dn/app/my-python-app

# system deps (tesseract + poppler come from packages.txt; nginx serves the UI)
apt-get update
apt-get install -y python3.11 python3.11-venv tesseract-ocr poppler-utils nginx apache2-utils

# node 20 for the frontend build
curl -fsSL https://deb.nodesource.com/setup_20.x | bash -
apt-get install -y nodejs

# python venv + prod deps
python3.11 -m venv /opt/dn/venv
/opt/dn/venv/bin/pip install --upgrade pip
/opt/dn/venv/bin/pip install -r "$APP/requirements-prod.txt"

# build the frontend
cd "$APP/react-prototype"
npm install
npm run build

# service user + unit
id dn >/dev/null 2>&1 || useradd --system --home /opt/dn dn
chown -R dn:dn /opt/dn
cp "$APP/deploy/dn-api.service" /etc/systemd/system/dn-api.service
systemctl daemon-reload
systemctl enable --now dn-api

# nginx site (edit the domain in nginx-dn.conf first, then run certbot)
cp "$APP/deploy/nginx-dn.conf" /etc/nginx/sites-available/dn
ln -sf /etc/nginx/sites-available/dn /etc/nginx/sites-enabled/dn
echo
echo "Next:"
echo "  1) htpasswd -c /etc/nginx/.htpasswd <reviewer>   # set the login"
echo "  2) edit /etc/nginx/sites-available/dn  (your domain)"
echo "  3) certbot --nginx -d <your-domain>              # TLS"
echo "  4) nginx -t && systemctl reload nginx"
echo "  5) Hetzner firewall: allow 443 + SSH only"
