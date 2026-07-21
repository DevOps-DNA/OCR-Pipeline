"""
Combined single-file OCR worker: runs PaddleOCR + Tesseract concurrently
on TWO threads, extracts the invoice number from each with the SAME regex
(so the comparison reflects OCR quality only), then applies a Paddle-anchored
confidence/label scheme.

Run with Python 3.11 (where paddle 2.6 / paddleocr 2.8 live).
Usage: python combined_worker.py <image_path>
Outputs one JSON line to stdout.

Scoring philosophy (Paddle is the proven-reliable engine; Tesseract only
confirms or contradicts — it never drags the score down by being silent):

    Paddle == Tesseract        -> 100  GREEN   both_agree
    Paddle only (Tess silent)  ->  85  YELLOW  paddle_only
    Paddle vs Tess differ      ->  35  RED     disagree   (the dangerous case)
    Tesseract only             ->  50  ORANGE  tess_only
    neither                    ->   0  GREY    none
"""
import json
import os
import re
import sys
import threading
from pathlib import Path

TESSERACT_CMD = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
PADDLE_MAX_DIM = 1000  # resize cap — keeps PaddleOCR memory bounded on 8GB RAM

# ---------------------------------------------------------------------------
# Shared invoice extraction (identical logic for both engines)
# ---------------------------------------------------------------------------
DN_PATTERN = re.compile(
    r"\b(?:DN|DNI|ON)\s*[/_\\\-\s]?\s*(\d{2})\s*[-/_\\\s]\s*(\d{2})\s*[-/_\\]?\s*(\d{3,5})\b",
    re.IGNORECASE,
)
T_PATTERN = re.compile(r"\b(T\d{4,6})\b")


def normalize_dn_serial(year_a: str, year_b: str, serial: str) -> str:
    if len(serial) == 5:
        serial = serial[-4:]
    return f"DN/{year_a}-{year_b}/{serial}"


def find_invoice(text: str) -> tuple[str, str]:
    for m in DN_PATTERN.finditer(text):
        return normalize_dn_serial(m.group(1), m.group(2), m.group(3)), "DN"
    for m in T_PATTERN.finditer(text):
        return m.group(1), "T"
    inv_label = re.search(
        r"(?:invoice\s*no\.?|inv\.?\s*no\.?)\s*[:\-#]?\s*([A-Za-z0-9][A-Za-z0-9/\-_]{2,20})",
        text, flags=re.IGNORECASE,
    )
    if inv_label:
        val = inv_label.group(1).strip()
        if len(val) >= 3 and val.upper() not in {"NO", "NUMBER", "DATE", "ORDER"}:
            fused = re.match(r"^(?:DN|DNI)[/_-]?(\d{2})[-/_](\d{2})(\d{4,5})$", val, re.IGNORECASE)
            if fused:
                val = normalize_dn_serial(fused.group(1), fused.group(2), fused.group(3))
            return val, "label"
    loose = re.search(r"(?:DN|DNI)[/_\\-](\d{2})[-/_\\](\d{2})[-/_\\]?(\d{3,5})", text, re.IGNORECASE)
    if loose:
        return normalize_dn_serial(loose.group(1), loose.group(2), loose.group(3)), "DN-loose"
    yr = re.search(r"\b(2\d)[-/](2\d)[/_\\-](\d{3,5})\b", text)
    if yr:
        return f"DN/{yr.group(1)}-{yr.group(2)}/{yr.group(3)}", "yr"
    return "", ""


# ---------------------------------------------------------------------------
# Engine runners (each fills a shared result dict; run on separate threads)
# ---------------------------------------------------------------------------
def run_paddle(file_path: Path, out: dict) -> None:
    try:
        from PIL import Image
        img = Image.open(file_path)
        w, h = img.size
        cleanup_path = None
        if w > PADDLE_MAX_DIM or h > PADDLE_MAX_DIM:
            import tempfile
            scale = PADDLE_MAX_DIM / max(w, h)
            img = img.convert("L").resize((int(w * scale), int(h * scale)), Image.LANCZOS)
            tmp = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
            img.save(tmp, format="JPEG", quality=90)
            tmp.close()
            ocr_path = tmp.name.replace("\\", "/")
            cleanup_path = tmp.name
        else:
            ocr_path = str(file_path).replace("\\", "/")

        from paddleocr import PaddleOCR
        engine = PaddleOCR(use_angle_cls=True, lang="en", show_log=False, use_gpu=False)
        result = engine.ocr(ocr_path, cls=True)

        if cleanup_path and os.path.exists(cleanup_path):
            os.unlink(cleanup_path)

        lines = []
        if result and result[0]:
            for item in result[0]:
                if item and len(item) >= 2:
                    txt = item[1][0] if isinstance(item[1], (list, tuple)) else str(item[1])
                    lines.append(txt)
        text = "\n".join(lines)
        inv, src = find_invoice(text)
        out["paddle_invoice"] = inv
        out["paddle_source"] = src
        out["paddle_lines"] = len(lines)
    except Exception as exc:
        out["paddle_error"] = str(exc)


def run_tesseract(file_path: Path, out: dict) -> None:
    try:
        import pytesseract
        from PIL import Image, ImageEnhance, ImageFilter, ImageOps
        if os.path.isfile(TESSERACT_CMD):
            pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD

        img = Image.open(file_path)
        img = ImageOps.exif_transpose(img).convert("L")
        w, h = img.size
        if w < 1800:  # upscale small scans for better OCR
            scale = 1800 / w
            img = img.resize((1800, int(h * scale)), Image.LANCZOS)
        img = ImageOps.autocontrast(img)
        img = ImageEnhance.Contrast(img).enhance(1.8)
        img = img.filter(ImageFilter.SHARPEN)

        text = pytesseract.image_to_string(img)
        inv, src = find_invoice(text)
        out["tess_invoice"] = inv
        out["tess_source"] = src
        out["tess_lines"] = len([ln for ln in text.splitlines() if ln.strip()])
    except Exception as exc:
        out["tess_error"] = str(exc)


# ---------------------------------------------------------------------------
# Paddle-anchored combination
# ---------------------------------------------------------------------------
def combine(paddle_inv: str, tess_inv: str) -> dict:
    p = (paddle_inv or "").strip()
    t = (tess_inv or "").strip()
    if p and t and p == t:
        return {"combined_invoice": p, "confidence": 100, "label": "GREEN", "agreement": "both_agree"}
    if p and t and p != t:
        # both engines read something, but they CONFLICT — highest-risk case
        return {"combined_invoice": p, "confidence": 35, "label": "RED", "agreement": "disagree"}
    if p and not t:
        # Paddle (reliable engine) alone — Tesseract silence is NOT a penalty
        return {"combined_invoice": p, "confidence": 85, "label": "YELLOW", "agreement": "paddle_only"}
    if t and not p:
        # only the weaker engine fired — verify carefully
        return {"combined_invoice": t, "confidence": 50, "label": "ORANGE", "agreement": "tess_only"}
    return {"combined_invoice": "", "confidence": 0, "label": "GREY", "agreement": "none"}


def main() -> None:
    if len(sys.argv) < 2:
        print(json.dumps({"error": "No file path provided"}))
        sys.exit(1)
    file_path = Path(sys.argv[1])
    if not file_path.exists():
        print(json.dumps({"error": f"File not found: {file_path}"}))
        sys.exit(1)

    out: dict = {
        "paddle_invoice": "", "paddle_source": "", "paddle_lines": 0,
        "tess_invoice": "", "tess_source": "", "tess_lines": 0,
    }
    # Two threads: both engines release the GIL (tesseract = subprocess, paddle = native),
    # so this is real parallelism. Per-file latency ~= max(paddle, tesseract).
    tp = threading.Thread(target=run_paddle, args=(file_path, out))
    tt = threading.Thread(target=run_tesseract, args=(file_path, out))
    tp.start(); tt.start()
    tp.join(); tt.join()

    out.update(combine(out["paddle_invoice"], out["tess_invoice"]))
    print(json.dumps(out))


if __name__ == "__main__":
    main()
