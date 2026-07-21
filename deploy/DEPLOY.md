# Deploying the DN review tool to a Hetzner VM

**What this deploys:** an internal review tool (document viewer + magnifier +
DB-lookup validation) for a small team. It is **not** the 200-reviewer scaled
product — that needs an ASGI rewrite + real auth (see "Not done" at the bottom).

## Server

- **Hetzner CCX23** (4 dedicated vCPU / 16 GB) minimum; CCX33 (8/32 GB) to batch
  all three doc types comfortably. **Dedicated** vCPU on purpose — PaddleOCR's
  MKL crashes get worse under shared-vCPU steal.
- **No GPU** — CPU PaddleOCR is fine for this offline batch volume.
- OS: **Ubuntu 24.04**.

## Layout on the box

```
/opt/dn/app          <- this repo (so /opt/dn/app/my-python-app/prod exists)
/opt/dn/data         <- DN_PROJECT_ROOT: dataset folders + generated CSVs
  ├─ BabyDataset POD/ BabyDataset PI/ BabyDataset PO/
  ├─ prod_results_{POD,PI,PO}.csv      (run the pipeline, or upload)
  └─ db.csv                            <- DN_DB_CSV (master-sheet export)
/opt/dn/venv         <- python venv
```

## Steps

1. Create the box, `ssh root@<ip>`.
2. Put the repo at `/opt/dn/app` and your data at `/opt/dn/data`
   (`scp`/`rsync` the dataset folders, `prod_results_*.csv`, and `db.csv`).
3. `bash /opt/dn/app/my-python-app/deploy/setup.sh`
   (installs deps, builds the frontend, starts the API under systemd).
4. Finish the public edge (printed at the end of setup.sh):
   - `htpasswd -c /etc/nginx/.htpasswd <reviewer>` — interim login.
   - edit the domain in `/etc/nginx/sites-available/dn`.
   - `certbot --nginx -d <domain>` — TLS.
   - `nginx -t && systemctl reload nginx`.
5. **Hetzner Cloud Firewall:** inbound allow **443** + **SSH from your IP only**.
   Nothing else. The API binds `127.0.0.1` so it is never directly public.

## Running the OCR batch on the box

```
cd /opt/dn/app/my-python-app
DN_PROJECT_ROOT=/opt/dn/data DN_DB_CSV=/opt/dn/data/db.csv \
  /opt/dn/venv/bin/python -m prod.run --type POD   # then PI, then PO
```
Writes `prod_results_<TYPE>.csv` the server reads. PI is the memory-heavy one —
watch `free -h`; this is exactly what the 16 GB buys you over the 8 GB dev box.

## Config knobs (env vars, all honored by the code)

| Var | Purpose | Service default |
|---|---|---|
| `DN_PROJECT_ROOT` | dataset + results root | `/opt/dn/data` |
| `DN_DB_CSV` | master-sheet export path | `/opt/dn/data/db.csv` |
| `DN_TESSERACT_CMD` | tesseract binary | `tesseract` |
| `DN_HOST` / `DN_PORT` | API bind | `127.0.0.1` / `8000` |
| `DN_CORS_ORIGIN` | CORS header (empty = none) | empty |

## NOT done (needed before real multi-user production)

- **Concurrency:** `prod/server.py` is a threaded stdlib `http.server`. Fine for a
  handful of reviewers; rewrite to FastAPI/uvicorn for ~200.
- **Auth:** nginx basic-auth is a stopgap. Financial docs need per-user login +
  an audit trail.
- **PI full clean run** is still unproven even at 16 GB — verify on the box.
