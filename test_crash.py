"""Minimal repro: does benchmark_paddle crash where test_one.py doesn't?"""
import sys, time
from pathlib import Path

DATASET = Path("E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD")
files = sorted(f for f in DATASET.iterdir() if f.suffix.lower() in {".jpg",".jpeg",".png"})
print(f"First 5 files in sorted order:", flush=True)
for f in files[:5]:
    print(f"  {f.name}", flush=True)

print("Loading engine...", flush=True)
from paddleocr import PaddleOCR
engine = PaddleOCR(use_angle_cls=True, lang="en", show_log=False, use_gpu=False)
print("Engine loaded.", flush=True)

# Test first file with str(Path) — same as benchmark does
fp = files[0]
path_backslash = str(fp)
path_forward = str(fp).replace("\\", "/")
print(f"Testing: {fp.name}", flush=True)
print(f"  backslash path: {path_backslash!r}", flush=True)
print(f"  forward  path: {path_forward!r}", flush=True)

print("OCR with forward slash...", flush=True)
t0 = time.time()
result = engine.ocr(path_forward, cls=True)
n = len(result[0]) if result and result[0] else 0
print(f"OK: {n} lines in {time.time()-t0:.1f}s", flush=True)
