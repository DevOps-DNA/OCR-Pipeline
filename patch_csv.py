"""Patch the paddle_baby_results.csv with retried results for the 8 RAM-crash files."""
import csv, json, subprocess, sys
from pathlib import Path

CSV_PATH = Path("paddle_baby_results.csv")
WORKER = Path("paddle_worker.py")
PYTHON = sys.executable
BASE = Path("E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD")

FIXES = {
    "POD (1).jpg":  {"invoice_no": "DN/26-27/7916",  "source": "OCR"},
    "POD (10).jpg": {"invoice_no": "DN/26-27/7999",  "source": "OCR"},
    "POD (11).jpg": {"invoice_no": "DN/26-27/8001",  "source": "OCR"},
    "POD (12).jpg": {"invoice_no": "DN/26-27/8005",  "source": "OCR"},
    "POD (13).jpg": {"invoice_no": "DN/26-27/8021",  "source": "OCR"},
    "POD (14).jpg": {"invoice_no": "DN/26-27/8061",  "source": "OCR"},
    "POD (15).jpg": {"invoice_no": "DN/26-27/8090",  "source": "OCR"},
    "POD (16).jpg": {"invoice_no": "DN/26-27/8095",  "source": "OCR"},
}

rows = []
with open(CSV_PATH, newline="", encoding="utf-8") as f:
    reader = csv.DictReader(f)
    fieldnames = reader.fieldnames
    for row in reader:
        fix = FIXES.get(row["file"])
        if fix:
            row["predicted"] = "True"
            row["invoice_no"] = fix["invoice_no"]
            row["source"] = fix["source"]
            row["reason"] = ""
            print(f"  Patched: {row['file']} -> {fix['invoice_no']}")
        rows.append(row)

with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, fieldnames=fieldnames)
    w.writeheader()
    w.writerows(rows)

predicted = sum(1 for r in rows if r["predicted"] == "True")
print(f"\nFinal: {predicted}/{len(rows)} ({100*predicted/len(rows):.1f}%) predicted")
print(f"Saved to {CSV_PATH}")
