"""Process baby dataset files one by one, printing after each one to find the crash."""
import sys
from pathlib import Path

DATASET = Path("E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD")
SUPPORTED = {".jpg", ".jpeg", ".png", ".tif", ".tiff"}

files = sorted(f for f in DATASET.iterdir() if f.suffix.lower() in SUPPORTED)
print(f"Total files: {len(files)}", flush=True)

from paddleocr import PaddleOCR
engine = PaddleOCR(use_angle_cls=True, lang="en", show_log=False, use_gpu=False)
print("Engine ready", flush=True)

for idx, fp in enumerate(files, 1):
    print(f"[{idx:02d}] Starting {fp.name} ...", end=" ", flush=True)
    try:
        from PIL import Image
        img = Image.open(fp)
        w, h = img.size
        print(f"({w}x{h})", end=" ", flush=True)
        result = engine.ocr(str(fp), cls=True)
        n = len(result[0]) if result and result[0] else 0
        print(f"OK ({n} lines)", flush=True)
    except Exception as exc:
        print(f"ERROR: {exc}", flush=True)
