"""
Standalone benchmark script — runs the DN Associates OCR pipeline
against the BabyDataset POD folder and writes a CSV + summary.

Usage (from my-python-app/):
    python benchmark.py
    python benchmark.py --dataset "E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD"
    python benchmark.py --dataset "E:/DN Associates/Mock Run for Benchmarking/MockData POD"
    python benchmark.py --deep          # use Deep Mode OCR (slow but thorough)
    python benchmark.py --out results.csv
"""

import argparse
import csv
import sys
import time
from pathlib import Path

# Make sure core/ is importable when running from project root
sys.path.insert(0, str(Path(__file__).parent))

from core.config import normalize_processing_settings, SUPPORTED_EXTENSIONS
from core.pipeline import analyze_document

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

DEFAULT_DATASET = Path("E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD")
DEFAULT_OUT = Path(__file__).parent / "benchmark_results.csv"

FIELDNAMES = [
    "file",
    "predicted",          # True / False
    "confidence",
    "invoice_no",
    "order_no",
    "customer",
    "doc_type",
    "ocr_mode",
    "ocr_quality",
    "ocr_calls",
    "elapsed_s",
    "reason",             # abstain_reason or confidence routing note
]

# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------

def run_benchmark(dataset_dir: Path, deep: bool, out_path: Path):
    files = sorted(
        f for f in dataset_dir.iterdir()
        if f.suffix.lower() in SUPPORTED_EXTENSIONS
    )
    if not files:
        print(f"No supported files found in: {dataset_dir}")
        sys.exit(1)

    settings = normalize_processing_settings({
        "processing_mode": "Deep Mode" if deep else "Balanced Mode",
        "enable_rotation_ocr": True,
        "enable_threshold_ocr": deep,
    })

    print(f"\nDataset : {dataset_dir}")
    print(f"Files   : {len(files)}")
    print(f"Mode    : {'Deep' if deep else 'Balanced'}")
    print(f"Output  : {out_path}\n")
    print(f"{'#':>4}  {'File':<35} {'Conf':>5}  {'Invoice':<20}  {'Customer':<20}  {'Result'}")
    print("-" * 100)

    rows = []
    predicted_count = 0
    abstained_count = 0

    for idx, file_path in enumerate(files, 1):
        t0 = time.time()
        try:
            result = analyze_document(file_path, settings=settings)
        except Exception as exc:
            elapsed = time.time() - t0
            rows.append({
                "file": file_path.name,
                "predicted": False,
                "confidence": 0,
                "invoice_no": "",
                "order_no": "",
                "customer": "",
                "doc_type": "ERROR",
                "ocr_mode": "",
                "ocr_quality": 0,
                "ocr_calls": 0,
                "elapsed_s": f"{elapsed:.1f}",
                "reason": f"EXCEPTION: {exc}",
            })
            abstained_count += 1
            print(f"{idx:>4}  {file_path.name:<35} {'':>5}  {'':20}  {'':20}  ERROR: {exc}")
            continue

        elapsed = time.time() - t0

        # analyze_document returns OUTPUT_COLUMNS-keyed dict (Title Case)
        confidence  = result.get("Confidence", 0)
        invoice_no  = result.get("Extracted Invoice No", "") or ""
        order_no    = result.get("Extracted Order No", "") or ""
        customer    = result.get("Customer/Hospital", "") or ""
        doc_type    = result.get("Document Type", "")
        ocr_mode    = result.get("OCR Mode Used", "")
        ocr_quality = result.get("OCR Quality Score", 0)
        ocr_calls   = result.get("OCR Calls Count", 0)
        abstain_reason = result.get("Remarks", "")

        predicted = confidence >= 1 and bool(invoice_no or order_no)

        if predicted:
            predicted_count += 1
            result_label = f"PREDICT  conf={confidence}"
        else:
            abstained_count += 1
            result_label = f"abstain  {abstain_reason or 'low confidence'}"

        rows.append({
            "file": file_path.name,
            "predicted": predicted,
            "confidence": confidence,
            "invoice_no": invoice_no,
            "order_no": order_no,
            "customer": customer,
            "doc_type": doc_type,
            "ocr_mode": ocr_mode,
            "ocr_quality": ocr_quality,
            "ocr_calls": ocr_calls,
            "elapsed_s": f"{elapsed:.1f}",
            "reason": abstain_reason,
        })

        short_inv = (invoice_no or order_no or "—")[:20]
        short_cust = (customer or "—")[:20]
        print(f"{idx:>4}  {file_path.name:<35} {confidence:>5}  {short_inv:<20}  {short_cust:<20}  {result_label}")

    # Write CSV
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(rows)

    # Summary
    total = len(files)
    pred_pct  = 100 * predicted_count / total if total else 0
    abst_pct  = 100 * abstained_count / total if total else 0

    print("\n" + "=" * 100)
    print(f"TOTAL FILES  : {total}")
    print(f"PREDICTED    : {predicted_count}  ({pred_pct:.1f}%)")
    print(f"ABSTAINED    : {abstained_count}  ({abst_pct:.1f}%)")
    print(f"\nCSV written  : {out_path}")
    print("=" * 100)

    # Break-down of predicted rows
    if predicted_count:
        print("\nPredicted rows detail:")
        print(f"  {'File':<35} {'Conf':>5}  {'Invoice':<22}  {'Customer'}")
        for r in rows:
            if r["predicted"]:
                print(f"  {r['file']:<35} {r['confidence']:>5}  {(r['invoice_no'] or r['order_no'] or '—'):<22}  {r['customer'] or '—'}")

    # Break-down of abstained rows
    if abstained_count:
        print("\nAbstained rows detail:")
        print(f"  {'File':<35}  {'Reason'}")
        for r in rows:
            if not r["predicted"]:
                print(f"  {r['file']:<35}  {r['reason'] or '—'}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="DN Associates OCR pipeline benchmark")
    parser.add_argument(
        "--dataset", type=Path, default=DEFAULT_DATASET,
        help="Path to folder of JPEG/PDF documents",
    )
    parser.add_argument(
        "--deep", action="store_true",
        help="Use Deep Mode OCR (slower, more thorough rotation + threshold passes)",
    )
    parser.add_argument(
        "--out", type=Path, default=DEFAULT_OUT,
        help="Output CSV path",
    )
    args = parser.parse_args()
    run_benchmark(args.dataset, args.deep, args.out)
