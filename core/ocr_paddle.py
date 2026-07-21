"""
PaddleOCR engine (v2.x API): lightweight alternative to Tesseract.
Focused on text extraction — PaddleOCR handles orientation internally.
"""

import re
from pathlib import Path

try:
    from paddleocr import PaddleOCR
    _ocr_engine = None

    def _get_engine():
        global _ocr_engine
        if _ocr_engine is None:
            _ocr_engine = PaddleOCR(
                use_angle_cls=True,
                lang="en",
                show_log=False,
                use_gpu=False,
            )
        return _ocr_engine

    PADDLE_AVAILABLE = True
except ImportError:
    PADDLE_AVAILABLE = False

    def _get_engine():
        raise RuntimeError("PaddleOCR is not installed")


def paddle_ocr_image(image_path) -> str:
    """Run PaddleOCR on a single image file. Returns all detected text joined."""
    engine = _get_engine()
    result = engine.ocr(str(image_path), cls=True)
    if not result or not result[0]:
        return ""
    lines = []
    for line_info in result[0]:
        if line_info and len(line_info) >= 2:
            text = line_info[1][0] if isinstance(line_info[1], (list, tuple)) else str(line_info[1])
            lines.append(text)
    return "\n".join(lines)


def extract_text_paddle(file_path) -> dict:
    """
    Extract text from an image or PDF using PaddleOCR.
    Returns dict with text, quality estimate, and call count.
    """
    file_path = Path(file_path)
    suffix = file_path.suffix.lower()

    if suffix == ".pdf":
        from pdf2image import convert_from_path
        pages = convert_from_path(str(file_path), dpi=200, first_page=1, last_page=1)
        if not pages:
            return {"text": "", "quality": 0, "calls": 0, "mode": "paddle"}
        # Save temp image for PaddleOCR
        import tempfile, os
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
            pages[0].save(tmp, format="JPEG")
            tmp_path = tmp.name
        try:
            text = paddle_ocr_image(tmp_path)
        finally:
            os.unlink(tmp_path)
        return {"text": text, "quality": _estimate_quality(text, file_path.name), "calls": 1, "mode": "paddle"}

    text = paddle_ocr_image(file_path)
    return {"text": text, "quality": _estimate_quality(text, file_path.name), "calls": 1, "mode": "paddle"}


def _estimate_quality(text: str, file_name: str = "") -> int:
    """Simple quality score — count of meaningful tokens."""
    combined = f"{text}\n{file_name}"
    return min(len(re.findall(r"[A-Za-z0-9]{3,}", combined)), 200)
