"""
Lean PaddleOCR benchmark — extracts invoice numbers only.
No classification, no customer detection, no confidence scoring overhead.

Self-contained: uses only PaddleOCR + regex. No core.rules dependency
so it can run on Python 3.11 (where PaddlePaddle is available).

Usage (run with Python 3.11):
    py -3.11 benchmark_paddle.py
    py -3.11 benchmark_paddle.py --dataset "E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD"
    py -3.11 benchmark_paddle.py --out paddle_results.csv
"""

import argparse
import csv
import json
import subprocess
import sys
import time
from pathlib import Path

# ---------------------------------------------------------------------------
# Subprocess-per-file approach (avoids MKL memory accumulation on 8GB RAM)
# Each file is OCR'd in a fresh Python process via paddle_worker.py
# ---------------------------------------------------------------------------

SUPPORTED_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".pdf"}
WORKER = Path(__file__).parent / "paddle_worker.py"
PYTHON = sys.executable  # use same Python 3.11 interpreter


MKL_CRASH_CODE = 3221225477  # 0xC0000005 — Windows STATUS_ACCESS_VIOLATION from MKL


def ocr_file_subprocess(file_path: Path, timeout: int = 120, retries: int = 2) -> dict:
    """
    Run paddle_worker.py for a single file in a fresh subprocess.
    Retries on MKL crash (0xC0000005) — RAM pressure usually clears between attempts.
    Returns dict with keys: invoice_no, source, lines, reason, error.
    """
    import time as _time
    last_error = ""
    for attempt in range(1, retries + 1):
        try:
            proc = subprocess.run(
                [PYTHON, str(WORKER), str(file_path)],
                capture_output=True, text=True, timeout=timeout,
            )
            stdout = proc.stdout.strip()
            if stdout:
                return json.loads(stdout)
            stderr = proc.stderr.strip()
            rc = proc.returncode
            last_error = f"Worker exit {rc}: {stderr[:200] if stderr else 'no output'}"
            # Only retry on MKL hard crash; other errors are permanent
            if rc != MKL_CRASH_CODE or attempt == retries:
                break
            # Brief pause to let system memory settle before retry
            _time.sleep(3)
        except subprocess.TimeoutExpired:
            return {"invoice_no": "", "source": "", "lines": 0, "error": "Timeout"}
        except Exception as exc:
            return {"invoice_no": "", "source": "", "lines": 0, "error": str(exc)}
    return {"invoice_no": "", "source": "", "lines": 0, "error": last_error}


# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

DEFAULT_DATASET = Path("E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD")
DEFAULT_OUT = Path(__file__).parent / "paddle_results.csv"

FIELDNAMES = ["file", "predicted", "invoice_no", "source", "elapsed_s", "reason"]


def run_benchmark(dataset_dir: Path, out_path: Path):
    files = sorted(
        f for f in dataset_dir.iterdir()
        if f.suffix.lower() in SUPPORTED_EXT
    )
    if not files:
        print(f"No supported files found in: {dataset_dir}")
        sys.exit(1)

    print(f"\nDataset : {dataset_dir}")
    print(f"Files   : {len(files)}")
    print(f"Engine  : PaddleOCR (invoice-only mode)")
    print(f"Output  : {out_path}\n")
    print(f"{'#':>4}  {'File':<35} {'Invoice':<25}  {'Source':<20}  {'Time':>6}")
    print("-" * 95)

    rows = []
    predicted = 0
    abstained = 0

    for idx, fp in enumerate(files, 1):
        t0 = time.time()
        res = ocr_file_subprocess(fp)
        elapsed = time.time() - t0

        inv = res.get("invoice_no", "")
        src = res.get("source", "")
        err = res.get("error", "")
        reason = err or res.get("reason", "")

        ok = bool(inv)
        if ok:
            predicted += 1
        else:
            abstained += 1

        rows.append({
            "file": fp.name, "predicted": ok,
            "invoice_no": inv, "source": src,
            "elapsed_s": f"{elapsed:.1f}", "reason": reason,
        })
        label = inv if inv else ("ERROR" if err else "ABSTAIN")
        src_display = src if src else ("-" if not err else "ERR")
        print(f"{idx:>4}  {fp.name:<35} {label:<25}  {src_display:<10}  {elapsed:>5.1f}s", flush=True)

    # Write CSV
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDNAMES)
        w.writeheader()
        w.writerows(rows)

    total = len(files)
    avg_t = sum(float(r["elapsed_s"]) for r in rows) / total if total else 0

    print("\n" + "=" * 95)
    print(f"TOTAL    : {total}")
    print(f"PREDICTED: {predicted}  ({100*predicted/total:.1f}%)")
    print(f"ABSTAINED: {abstained}  ({100*abstained/total:.1f}%)")
    print(f"AVG TIME : {avg_t:.1f}s/file")
    print(f"CSV      : {out_path}")
    print("=" * 95)

    if predicted:
        print("\nPredicted:")
        for r in rows:
            if r["predicted"]:
                print(f"  {r['file']:<35} {r['invoice_no']:<25}  via {r['source']}")
    if abstained:
        print("\nAbstained:")
        for r in rows:
            if not r["predicted"]:
                print(f"  {r['file']:<35} {r['reason']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PaddleOCR invoice-only benchmark")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    run_benchmark(args.dataset, args.out)
