"""
One-time PaddleOCR model download (det + rec + cls).

Run this ONCE before any concurrent OCR run so every worker hits a warm
~/.paddleocr cache. Without it, several cold workers race to download the same
.tar model files at once and corrupt each other ('unexpected end of data',
missing .tar, or an OOM/SIGKILL on the simultaneous cold start).

    python -m prod.warmup   ->  prints WARMUP_OK

Reuses ocr_worker._get_paddle_engine so the exact same model config is fetched
(no drift between warm-up and the real workers).
"""
import numpy as np

from prod.ocr_worker import _get_paddle_engine


def main():
    eng = _get_paddle_engine()
    eng.ocr(np.full((64, 64, 3), 255, dtype=np.uint8), cls=True)
    print("WARMUP_OK")


if __name__ == "__main__":
    main()
