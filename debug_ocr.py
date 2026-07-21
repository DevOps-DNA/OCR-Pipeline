"""Debug: show raw OCR lines for POD(1),(2),(3) to diagnose fused format."""
import re, sys
from pathlib import Path

_engine = None

def get_engine():
    global _engine
    if _engine is None:
        from paddleocr import PaddleOCR
        _engine = PaddleOCR(use_angle_cls=True, lang="en", show_log=False, use_gpu=False)
    return _engine


def _resize_if_large(file_path: Path, max_dim: int = 1200) -> str:
    from PIL import Image
    import tempfile, os
    img = Image.open(file_path)
    w, h = img.size
    if w <= max_dim and h <= max_dim:
        return str(file_path)
    scale = max_dim / max(w, h)
    img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    tmp = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
    img.save(tmp, format="JPEG", quality=85)
    tmp.close()
    return tmp.name


def ocr_file(file_path: Path):
    import os
    engine = get_engine()
    resized_path = _resize_if_large(file_path)
    try:
        result = engine.ocr(resized_path, cls=True)
    finally:
        if resized_path != str(file_path) and os.path.exists(resized_path):
            os.unlink(resized_path)
    if not result or not result[0]:
        return []
    lines = []
    for item in result[0]:
        if item and len(item) >= 2:
            txt = item[1][0] if isinstance(item[1], (list, tuple)) else str(item[1])
            lines.append(txt)
    return lines


DATASET = Path("E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD")
targets = ["POD (1).jpg", "POD (2).jpg", "POD (3).jpg", "POD (4).jpg"]

for name in targets:
    fp = DATASET / name
    if not fp.exists():
        print(f"{name}: NOT FOUND"); continue
    print(f"\n{'='*60}")
    print(f"FILE: {name}")
    print(f"{'='*60}")
    lines = ocr_file(fp)
    print(f"Total lines: {len(lines)}")
    for i, line in enumerate(lines):
        print(f"  [{i:02d}] {repr(line)}")
    # Show invoice-related lines
    print("  --- invoice-related ---")
    for line in lines:
        if any(kw in line.lower() for kw in ["invoice", "dn/", "dn-", "/26", "t6", "t5", "inv"]):
            print(f"  >>> {repr(line)}")
