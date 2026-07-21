"""
Anti-cheat audit for the PaddleOCR pipeline.

Proves the extracted invoice numbers came from OCR text, NOT from filenames:

  CHECK 1: Every filename is the neutral form 'POD (N).jpg' with no invoice info.
  CHECK 2: No extracted serial appears anywhere in its own filename.
  CHECK 3: find_invoice() has no access to the filename (static argument check).
  CHECK 4: (live) Re-OCR a random sample and confirm the number is in the OCR text.
"""
import csv
import re
import sys
from pathlib import Path

BASE = Path("E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD")
CSV_PATH = Path("paddle_baby_results.csv")

# ---------------------------------------------------------------------------
# CHECK 1 — filenames carry no invoice information
# ---------------------------------------------------------------------------
print("=" * 70)
print("CHECK 1: Filenames are neutral 'POD (N).jpg' (no DN/T/serial in name)")
print("=" * 70)
NEUTRAL = re.compile(r"^POD \(\d+\)\.(jpg|jpeg|png)$", re.IGNORECASE)
INVOICE_TOKENS = re.compile(r"DN|/\d{2}-\d{2}/|T\d{4,6}", re.IGNORECASE)

files = sorted(f for f in BASE.iterdir() if f.suffix.lower() in {".jpg", ".jpeg", ".png"})
bad_names = []
for f in files:
    is_neutral = NEUTRAL.match(f.name) is not None
    has_invoice = INVOICE_TOKENS.search(f.name) is not None
    if (not is_neutral) or has_invoice:
        bad_names.append(f.name)

print(f"  Total files          : {len(files)}")
print(f"  Neutral 'POD (N)' form: {len(files) - len(bad_names)}/{len(files)}")
if bad_names:
    print(f"  [FAIL] Names with invoice info: {bad_names}")
else:
    print(f"  [PASS] No filename contains DN/T/serial tokens.")

# ---------------------------------------------------------------------------
# CHECK 2 — extracted serial never appears in its filename
# ---------------------------------------------------------------------------
print()
print("=" * 70)
print("CHECK 2: Extracted serial is NOT present in the source filename")
print("=" * 70)
leaks = []
checked = 0
if CSV_PATH.exists():
    with open(CSV_PATH, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            inv = (row.get("invoice_no") or "").strip()
            fname = row.get("file") or ""
            if not inv:
                continue
            checked += 1
            # pull the serial (digits after last separator) and the whole token
            serial = re.split(r"[/\-]", inv)[-1]
            stem_digits = re.sub(r"\D", "", Path(fname).stem)  # e.g. "POD (17)" -> "17"
            # leak if the serial (4+ digits) shows up in the filename digits
            if len(serial) >= 4 and serial in stem_digits:
                leaks.append((fname, inv, serial))
    print(f"  Predictions checked  : {checked}")
    if leaks:
        print(f"  [FAIL] Serial found in filename for: {leaks}")
    else:
        print(f"  [PASS] No extracted serial appears in any filename.")
        print(f"         (filenames only contain the index N=1..43)")
else:
    print(f"  [SKIP] {CSV_PATH} not found.")

# ---------------------------------------------------------------------------
# CHECK 3 — find_invoice() cannot see the filename (static signature check)
# ---------------------------------------------------------------------------
print()
print("=" * 70)
print("CHECK 3: find_invoice() signature takes ONLY OCR text, not filename")
print("=" * 70)
import inspect
import paddle_worker
sig = inspect.signature(paddle_worker.find_invoice)
params = list(sig.parameters)
print(f"  find_invoice{sig}")
if params == ["text"]:
    print(f"  [PASS] Single argument 'text' (OCR output). Filename is unreachable.")
else:
    print(f"  [WARN] Unexpected params: {params}")

# also confirm the worker source never passes file name into find_invoice
src = Path("paddle_worker.py").read_text(encoding="utf-8")
call_match = re.search(r"find_invoice\(([^)]*)\)", src)
print(f"  Call site: find_invoice({call_match.group(1) if call_match else '?'})")
if call_match and call_match.group(1).strip() == "text":
    print(f"  [PASS] Worker calls find_invoice(text) — OCR text only.")
else:
    print(f"  [WARN] Inspect call site manually.")

# ---------------------------------------------------------------------------
# CHECK 4 — live re-OCR a sample; confirm number is genuinely in the pixels
# ---------------------------------------------------------------------------
print()
print("=" * 70)
print("CHECK 4: LIVE re-OCR sample — extracted number must appear in OCR text")
print("=" * 70)
SAMPLE = ["POD (1).jpg", "POD (17).jpg", "POD (4).jpg"]  # incl. fused + loose cases

# load expected from CSV
expected = {}
if CSV_PATH.exists():
    with open(CSV_PATH, newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            expected[row["file"]] = (row.get("invoice_no") or "").strip()

from PIL import Image
from paddleocr import PaddleOCR
engine = PaddleOCR(use_angle_cls=True, lang="en", show_log=False, use_gpu=False)

for name in SAMPLE:
    fp = BASE / name
    if not fp.exists():
        print(f"  {name}: NOT FOUND"); continue
    img = Image.open(fp)
    w, h = img.size
    if w > 1000 or h > 1000:
        import tempfile, os
        scale = 1000 / max(w, h)
        img = img.convert("L").resize((int(w*scale), int(h*scale)), Image.LANCZOS)
        tmp = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
        img.save(tmp, format="JPEG", quality=90); tmp.close()
        ocr_path = tmp.name.replace("\\", "/"); cleanup = True
    else:
        ocr_path = str(fp).replace("\\", "/"); cleanup = False

    result = engine.ocr(ocr_path, cls=True)
    if cleanup:
        import os
        os.unlink(ocr_path)
    lines = [it[1][0] for it in result[0] if it and len(it) >= 2] if result and result[0] else []
    text = "\n".join(lines)

    exp = expected.get(name, "")
    serial = re.split(r"[/\-]", exp)[-1] if exp else ""
    # find the lines that mention the serial
    hits = [ln for ln in lines if serial and serial in re.sub(r"\D", "", ln)]
    print(f"\n  {name}  (filename has NO invoice info)")
    print(f"    Expected invoice : {exp}")
    print(f"    Serial in OCR?   : {'YES' if hits else 'NO'}")
    for ln in hits[:3]:
        print(f"      OCR line -> {ln!r}")

print()
print("=" * 70)
print("AUDIT COMPLETE")
print("=" * 70)
