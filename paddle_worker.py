"""
Single-file PaddleOCR worker.
Called by benchmark_paddle.py as a subprocess.
Usage: python paddle_worker.py <image_path>
Outputs one JSON line to stdout: {"invoice_no": "...", "source": "...", "lines": N}
On failure: {"error": "..."}
"""
import json
import re
import sys
from pathlib import Path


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
    # 1. DN pattern (strict boundary)
    for m in DN_PATTERN.finditer(text):
        return normalize_dn_serial(m.group(1), m.group(2), m.group(3)), "OCR"

    # 2. T-prefix
    for m in T_PATTERN.finditer(text):
        return m.group(1), "OCR"

    # 3. Invoice label (captures merged "Invoice NoDN/26-27/7916" token too)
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
            return val, "OCR"

    # 4. Loose DN scan (no boundary — catches "NoDN/...")
    loose = re.search(r"(?:DN|DNI)[/_\\-](\d{2})[-/_\\](\d{2})[-/_\\]?(\d{3,5})", text, re.IGNORECASE)
    if loose:
        return normalize_dn_serial(loose.group(1), loose.group(2), loose.group(3)), "OCR-loose"

    # 5. Year-range + serial fallback
    yr = re.search(r"\b(2\d)[-/](2\d)[/_\\-](\d{3,5})\b", text)
    if yr:
        return f"DN/{yr.group(1)}-{yr.group(2)}/{yr.group(3)}", "OCR-yr"

    return "", ""


def main():
    if len(sys.argv) < 2:
        print(json.dumps({"error": "No file path provided"}))
        sys.exit(1)

    file_path = Path(sys.argv[1])
    if not file_path.exists():
        print(json.dumps({"error": f"File not found: {file_path}"}))
        sys.exit(1)

    try:
        from PIL import Image
        img = Image.open(file_path)
        w, h = img.size

        # Resize if large (memory constraint for 8GB RAM machines)
        max_dim = 1000
        if w > max_dim or h > max_dim:
            import tempfile, os
            scale = max_dim / max(w, h)
            img = img.convert("L").resize((int(w * scale), int(h * scale)), Image.LANCZOS)
            tmp = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
            img.save(tmp, format="JPEG", quality=90)
            tmp.close()
            ocr_path = tmp.name.replace("\\", "/")
            cleanup = True
        else:
            ocr_path = str(file_path).replace("\\", "/")
            cleanup = False

        from paddleocr import PaddleOCR
        engine = PaddleOCR(use_angle_cls=True, lang="en", show_log=False, use_gpu=False)
        result = engine.ocr(ocr_path, cls=True)

        if cleanup:
            import os
            if os.path.exists(ocr_path):
                os.unlink(ocr_path)

        if not result or not result[0]:
            print(json.dumps({"invoice_no": "", "source": "", "lines": 0, "reason": "OCR returned no text"}))
            return

        lines = []
        for item in result[0]:
            if item and len(item) >= 2:
                txt = item[1][0] if isinstance(item[1], (list, tuple)) else str(item[1])
                lines.append(txt)

        text = "\n".join(lines)
        inv, src = find_invoice(text)
        reason = "" if inv else ("No invoice pattern matched" if text.strip() else "OCR returned no text")
        print(json.dumps({"invoice_no": inv, "source": src, "lines": len(lines), "reason": reason}))

    except Exception as exc:
        print(json.dumps({"error": str(exc)}))
        sys.exit(1)


if __name__ == "__main__":
    main()
