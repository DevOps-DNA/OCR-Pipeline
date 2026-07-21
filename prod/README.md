# DN Associates — Production OCR & Review (`prod/`)

OCR pipeline + manual-review web app for three document types (POD / PI / PO).
Each document is OCR'd to extract its key number, the number is validated against
the master sheet, and **every file is verified by a human** — no auto-accept.

> This is the production system. The top-level `README.md`, `core/`, `app.py`, and
> the `benchmark_*` scripts describe the older Streamlit/dual-engine prototype.

---

## What it does

| Type | Document | Number extracted | Source format |
|------|----------|------------------|---------------|
| **POD** | Proof of Delivery | DN invoice no. (`DN/26-27/7916`, `T#####`) | scanned JPG |
| **PI**  | Purchase Invoice | Tax Invoice no. (`SD…` / `SI…`) | scanned PDF |
| **PO**  | Purchase Order | Order / PO no. (`589`, `5374`) | mostly born-digital PDF |

Per file it produces: `number, source, status (always REVIEW), in_db (on/off
record), error`. A human then confirms or corrects every one.

---

## Architecture

### Extraction cascade — one shared router (`ocr_worker.py :: process`)

```
ROUTER (process) — sniffs the format
  .pdf  ──► PDF engine
  │         1. has a text layer?      → read text          (no OCR, exact, free)
  │         2. wraps a scanned image? → pull native image  ─┐
  │         3. neither?               → render page @DPI    ─┤
  .jpg/.png/... ──────────────────────────────────────────┤
                                                            ▼
                          IMAGE ENGINE (PaddleOCR, rotation-aware + zone-crop)
```

- **Single engine: PaddleOCR** (Tesseract removed — one engine halves RAM/time; the
  Excel-DB lookup is a stronger cross-check than a second OCR guess).
- **Rotation-aware:** retries 90/270/180 if the labelled number isn't found upright.
- **Zone-crop escalation:** re-OCRs a high-res crop of the number region on a miss.
- **No confidence scoring** — every file is `REVIEW`; the triage signal is the DB lookup.

### Modules
| File | Role |
|------|------|
| `config.py` | doc-type registry (patterns, DPI, zone, field label, dataset path) |
| `extract.py` | type-aware number extraction (DN / SD-SI / order; ignores Requisition list) |
| `ocr_worker.py` | per-file: router → PDF/image engine → rotation + zone escalation |
| `db_check.py` | **read-only** validation vs the master sheet's local CSV export |
| `cache.py` | content-hash result cache |
| `pipeline.py` | orchestrator: cache → parallel text-layer → serial OCR + manifest |
| `run.py` | entry point: `python -m prod.run --type POD\|PI\|PO` |
| `server.py` | stdlib web server (review pages, image render, refresh API) |
| `review.py` | swipe-deck review screen (one card at a time) |
| `review_index.py` | landing page / type selector |

### DB validation (`db_check.py`) — never writes to the sheet
Validates each extracted number against a **local CSV export** of the production
Google Sheet (folder1=PODs, folder2=POs, folder3=PIs). Strips the sheet's filename
noise (`13692 D.N. ASSOCIATES.pdf`, `23046 11.08.2025.jpg`, `d.n asso 145651.pdf`)
while preserving real IDs (`MHTH17500047361`, `NEPBWD-00232`). Update the sheet →
re-export the CSV (`db_check.DB_CSV`) → click **Refresh DB** in the UI.

---

## Running it

Python **3.11** (PaddleOCR/paddle live there).

```bash
# 1. extract numbers for a type  -> prod_results_<TYPE>.csv (+ .manifest.json)
python3.11 -m prod.run --type PO              # or POD / PI
python3.11 -m prod.pipeline PI --offset 0 --limit 10   # chunked, for 8 GB boxes

# 2. build the review pages + landing index
python3.11 -m prod.review_index

# 3. serve the app  -> http://localhost:8000/
python3.11 -m prod.server
```

### The review UI
Pick a type → swipe-deck reviewer: one document per card, **Tinder-style swipe**
(drag / `←` `→`), hairline verdict marks, `C` correct, `W` wrong, `Z` zoom.
**Correct** → next; **Wrong** → reveals a pre-filled fix box; **no number** →
type it in. **Refresh DB** re-validates; **Export** downloads the verdicts CSV.

---

## Status (verified vs known-limited)

- **POD** — VERIFIED: 43/43 extracted, 0 errors. *(on-record = 0: the sheet keys PODs
  by filename number; OCR reads the `DN/…` invoice number — different identifiers.
  Decide which field POD should validate against.)*
- **PO** — VERIFIED: 44/45 extracted, 34 on-record, 0 errors. Fast (mostly text-layer).
- **PI** — works **per file**, but a full 45-file serial OCR run **does not complete on
  8 GB** (memory fragments ~file 20, then crashes/stalls — confirmed across full runs,
  reboot, and chunking). PI runs clean in one ~15-min pass on a ≥16 GB box.

See `../VERIFICATION.md` for the per-feature evidence ledger.

---

## Deployment

~50–100 docs/day, bursty; the DB stays in Excel/Sheets (no separate DB to host).
Cheapest fit: one small always-on box (e.g. Hetzner CPX31 ~€15/mo, 8 GB+) or a
scale-to-zero serverless target. **The 8 GB local memory wall (PI) disappears on any
≥16 GB box.** The stdlib server is the always-on website; reviewers hit one URL.

## Known constraints

- 8 GB RAM cannot complete PI's full OCR batch in one pass (dominant blocker).
- PaddleOCR / pypdfium2 are **not thread-safe** — the server serializes renders.
- The Google Sheet is read-only via a local CSV export (no live API yet).
- Review verdicts live in the browser tab until **Export** is clicked.
- The header logo is a recreated SVG wordmark; drop `logo.png` to swap the real one.
