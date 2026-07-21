"""
Combined PaddleOCR + Tesseract benchmark with Paddle-anchored confidence scoring.

Runs combined_worker.py once per file in a fresh subprocess (memory-safe on 8GB RAM).
Each worker runs both engines on 2 threads and returns both invoice numbers plus a
combined confidence + colour label.

Run with Python 3.11:
    py -3.11 benchmark_combined.py
    py -3.11 benchmark_combined.py --dataset "E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD"
"""
import argparse
import csv
import json
import subprocess
import sys
import time
from pathlib import Path

SUPPORTED_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".pdf"}
WORKER = Path(__file__).parent / "combined_worker.py"
PYTHON = sys.executable
MKL_CRASH_CODE = 3221225477  # 0xC0000005 — Windows access violation from MKL under RAM pressure

DEFAULT_DATASET = Path("E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD")
DEFAULT_OUT = Path(__file__).parent / "combined_results.csv"

FIELDNAMES = [
    "file", "predicted", "combined_invoice", "confidence", "label", "agreement",
    "paddle_invoice", "tess_invoice", "elapsed_s", "reason",
]


def ocr_file(file_path: Path, timeout: int = 180, retries: int = 2) -> dict:
    last_error = ""
    for attempt in range(1, retries + 1):
        try:
            proc = subprocess.run(
                [PYTHON, str(WORKER), str(file_path)],
                capture_output=True, text=True, timeout=timeout,
            )
            stdout = proc.stdout.strip()
            if stdout:
                # worker may print warnings before the JSON line — take the last line
                return json.loads(stdout.splitlines()[-1])
            rc = proc.returncode
            last_error = f"Worker exit {rc}: {(proc.stderr or '').strip()[:200] or 'no output'}"
            if rc != MKL_CRASH_CODE or attempt == retries:
                break
            time.sleep(3)
        except subprocess.TimeoutExpired:
            return {"error": "Timeout"}
        except Exception as exc:
            return {"error": str(exc)}
    return {"error": last_error}


def run_benchmark(dataset_dir: Path, out_path: Path) -> None:
    files = sorted(f for f in dataset_dir.iterdir() if f.suffix.lower() in SUPPORTED_EXT)
    if not files:
        print(f"No supported files found in: {dataset_dir}")
        sys.exit(1)

    print(f"\nDataset : {dataset_dir}")
    print(f"Files   : {len(files)}")
    print(f"Engines : PaddleOCR + Tesseract (2 threads/file), Paddle-anchored scoring")
    print(f"Output  : {out_path}\n")
    print(f"{'#':>3}  {'File':<16} {'Paddle':<16} {'Tess':<16} {'Combined':<16} {'Conf':>4} {'Label':<7} {'t':>5}")
    print("-" * 100)

    rows = []
    counts = {"GREEN": 0, "YELLOW": 0, "ORANGE": 0, "RED": 0, "GREY": 0}
    for idx, fp in enumerate(files, 1):
        t0 = time.time()
        res = ocr_file(fp)
        elapsed = time.time() - t0

        err = res.get("error", "")
        combined = res.get("combined_invoice", "")
        conf = res.get("confidence", 0)
        label = res.get("label", "GREY") if not err else "GREY"
        agreement = res.get("agreement", "") if not err else "error"
        paddle_inv = res.get("paddle_invoice", "")
        tess_inv = res.get("tess_invoice", "")
        reason = err or agreement

        counts[label] = counts.get(label, 0) + 1
        rows.append({
            "file": fp.name, "predicted": bool(combined),
            "combined_invoice": combined, "confidence": conf, "label": label,
            "agreement": agreement, "paddle_invoice": paddle_inv,
            "tess_invoice": tess_inv, "elapsed_s": f"{elapsed:.1f}", "reason": reason,
        })
        print(f"{idx:>3}  {fp.name:<16} {paddle_inv or '-':<16} {tess_inv or '-':<16} "
              f"{combined or '-':<16} {conf:>4} {label:<7} {elapsed:>4.0f}s", flush=True)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=FIELDNAMES)
        w.writeheader()
        w.writerows(rows)

    total = len(files)
    predicted = sum(1 for r in rows if r["predicted"])
    agree = counts.get("GREEN", 0)
    avg_t = sum(float(r["elapsed_s"]) for r in rows) / total if total else 0
    print("\n" + "=" * 100)
    print(f"TOTAL        : {total}")
    print(f"PREDICTED    : {predicted} ({100*predicted/total:.1f}%)")
    print(f"GREEN  (both agree, conf 100) : {counts.get('GREEN',0)}")
    print(f"YELLOW (paddle only,  conf 85): {counts.get('YELLOW',0)}")
    print(f"ORANGE (tess only,    conf 50): {counts.get('ORANGE',0)}")
    print(f"RED    (DISAGREE,     conf 35): {counts.get('RED',0)}  <- reviewer must pick")
    print(f"GREY   (none / error,  conf 0): {counts.get('GREY',0)}")
    print(f"AVG TIME     : {avg_t:.1f}s/file")
    print(f"CSV          : {out_path}")
    print("=" * 100)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Combined Paddle+Tesseract benchmark")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    run_benchmark(args.dataset, args.out)
