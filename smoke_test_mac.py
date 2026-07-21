"""
Mac/control-box smoke test for the prod/ pipeline.

Exercises everything that runs on Apple Silicon WITHOUT live PaddleOCR (which
segfaults on arm64 — that half is verified on the Linux box, see VERIFICATION.md):
  1. imports          — the whole prod package loads
  2. paths            — auto-detected dataset root + DB CSV resolve to real files
  3. extract_number   — the type-aware regex (POD / PI / PO), pure, no OCR
  4. db_check.in_db   — read-only master-sheet lookup
  5. PDF text-layer   — LIVE digital extraction over the PO dataset (pypdfium2,
                        paddle-free) — this is how 43/45 POs really resolve
  6. review server    — /api/docs, /api/validate, /img render (if it's running)

Run:  ./.venv/bin/python smoke_test_mac.py
Exit code 0 = all non-OCR layers healthy on this machine.
"""
import sys
import urllib.parse
import urllib.request
from pathlib import Path

PASS, FAIL = "PASS", "FAIL"
results = []


def check(name, cond, detail=""):
    results.append((PASS if cond else FAIL, name, detail))
    print(f"  [{PASS if cond else FAIL}] {name}" + (f" — {detail}" if detail else ""))
    return cond


print("\n=== prod/ smoke test (Mac / no live OCR) ===\n")

# 1. imports ----------------------------------------------------------------
print("1. imports")
try:
    from prod import config, extract, db_check, ocr_worker, pipeline, server  # noqa
    check("prod package imports", True)
except Exception as e:
    check("prod package imports", False, repr(e))
    print("\nFATAL: cannot import prod — aborting.")
    sys.exit(1)

# 2. paths ------------------------------------------------------------------
print("2. auto-detected paths")
for t in ("POD", "PI", "PO"):
    ds = Path(config.doc_type_config(t)["dataset"])
    check(f"dataset {t}", ds.exists(), str(ds))
check("DB CSV", Path(db_check.DB_CSV).exists(), str(db_check.DB_CSV))

# 3. extraction (pure regex) ------------------------------------------------
print("3. extract_number (regex, no OCR)")
cases = [
    ("PO No. : 5374", "order", "5374"),
    ("ORDER NO - 589", "order", "589"),
    ("Requisition No. : 1308,1306", "order", ""),          # must IGNORE requisition list
    ("Tax Invoice No : SD2509081980", "supplier", "SD2509081980"),
    ("Invoice DN/26-27/7916 dated", "dn", "DN/26-27/7916"),
]
for text, ex, want in cases:
    got, _ = extract.extract_number(text, ex)
    check(f"{ex}: {text[:32]!r} -> {want or 'EMPTY'!r}", got == want, f"got {got!r}")

# 4. DB lookup --------------------------------------------------------------
print("4. db_check.in_db (read-only)")
for t in ("POD", "PI", "PO"):
    st = db_check.db_stats(t)
    check(f"DB {t} loaded", st.get("available") and st.get("count", 0) > 0,
          f"{st.get('count', 0)} numbers on record")

# 5. LIVE PDF text-layer over the PO dataset (paddle-free) ------------------
print("5. live PDF text-layer extraction (pypdfium2, no paddle)")
po_ds = Path(config.doc_type_config("PO")["dataset"])
pdfs = sorted(p for p in po_ds.iterdir() if p.suffix.lower() == ".pdf")
resolved = 0
for p in pdfs:
    r = ocr_worker.digital_text_result("PO", p)   # None if no text layer / no number
    if r and r.get("number"):
        resolved += 1
check(f"PO text-layer resolved {resolved}/{len(pdfs)} PDFs live on this Mac",
      resolved >= 40, f"{resolved} resolved without OCR")

# 6. review server (optional — only if already running) ---------------------
print("6. review server endpoints (skip if not running)")
base = "http://127.0.0.1:8000"
try:
    import json
    with urllib.request.urlopen(base + "/api/docs/POD", timeout=10) as f:
        d = json.load(f)
    check("/api/docs/POD", d.get("total", 0) > 0, f"{d.get('total')} docs")
    with urllib.request.urlopen(base + "/api/validate/PI", timeout=15) as f:
        v = json.load(f)
    check("/api/validate/PI", v.get("total", 0) > 0,
          f"on {v.get('on')} / off {v.get('off')} / none {v.get('none')}")
    # render one image (PIL/pypdfium2 on arm64)
    fn = urllib.parse.quote(d["docs"][0]["filename"])
    with urllib.request.urlopen(base + "/img/POD/" + fn, timeout=30) as f:
        img = f.read()
    check("/img render", img[:2] == b"\xff\xd8", f"{len(img)} bytes JPEG")
except Exception as e:
    print(f"  [skip] server not reachable ({type(e).__name__}) — start it with:")
    print("         DN_HOST=127.0.0.1 ./.venv/bin/python -m prod.server")

# summary -------------------------------------------------------------------
fails = [r for r in results if r[0] == FAIL]
print(f"\n=== {len(results)-len(fails)}/{len(results)} checks PASS ===")
print("NOTE: live PaddleOCR is NOT exercised here (segfaults on arm64) — it is "
      "verified on the Linux box (Run 6). This covers every other layer.")
sys.exit(1 if fails else 0)
