"""
Single-file OCR worker — the unit the orchestrator runs in an isolated subprocess.

    python -m prod.ocr_worker <DOC_TYPE> <file_path>
    -> one JSON line on stdout

DECISION: one document per fresh process.
WHY: PaddleOCR on Intel MKL leaks and intermittently hard-crashes
(0xC0000005) under memory pressure on 8 GB RAM. A subprocess gives every file a
clean memory slate, lets the parent enforce a hard timeout, and guarantees one
bad file can never take down a 200-file batch. The cost (re-loading the model
per file) is acceptable for correctness-critical, crore-value documents.

DECISION: render → single PaddleOCR pass (rotation-aware) → type-aware extract.
WHY: Tesseract and QR/confidence scoring were removed — one engine halves RAM/time,
and the Excel-DB membership lookup (db_check.py) is a stronger cross-check than a
second OCR guess. The triage signal is the DB hit, not engine agreement.
"""
import json
import os
import sys
import tempfile
from pathlib import Path

# package-relative imports work because the orchestrator runs us with -m
from prod.config import PADDLE_MAX_DIM, doc_type_config
from prod.extract import extract_number


# ---------------------------------------------------------------------------
# Rendering — format-agnostic. Returns a full-resolution PIL image of page 1.
# DECISION: pypdfium2 for PDFs (not pdf2image/poppler).
# WHY: poppler is not installed and needs a separate binary on PATH; pypdfium2
# bundles Google's PDFium as a wheel — zero external dependency, already present,
# and renders the born-digital PI/PO PDFs crisply.
# ---------------------------------------------------------------------------
def load_page_image(file_path: Path, dpi: int):
    from PIL import Image, ImageOps
    if file_path.suffix.lower() == ".pdf":
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(file_path))
        try:
            page = pdf[0]
            pil = page.render(scale=dpi / 72).to_pil()
            return pil.convert("RGB")
        finally:
            pdf.close()
    return ImageOps.exif_transpose(Image.open(file_path)).convert("RGB")


def embedded_fullpage_image(file_path: Path):
    """If a PDF page is essentially ONE large raster (a scan wrapped in a PDF —
    "PDF-wrapped JPEG"), return that NATIVE-resolution PIL image; else None.
    Native res beats a fixed-DPI re-render: PO(21) carries a 4913x6969 scan that
    a 220-DPI render would blur into an unreadable mess."""
    if file_path.suffix.lower() != ".pdf":
        return None
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(file_path))
        try:
            page = pdf[0]
            best, best_area = None, 0
            for obj in page.get_objects():
                if getattr(obj, "type", None) != 3:  # 3 = image object
                    continue
                try:
                    pil = obj.get_bitmap().to_pil()
                except Exception:
                    continue
                area = pil.size[0] * pil.size[1]
                if area > best_area:
                    best, best_area = pil.convert("RGB"), area
            # only treat it as "the page scan" if it's big (ignore logos/stamps)
            if best is not None and min(best.size) >= 1000:
                return best
            return None
        finally:
            pdf.close()
    except Exception:
        return None


# Memory guard. Native embedded scans can be 34MP (PO(21)=4913×6969); OCR'd full
# page + zone-crop they OOM 8GB (0xC0000005). 1500px is the PROVEN-safe size that
# still yields the number (PO(21)→1073 via Tesseract). Rendered pages / JPGs are
# already DPI/size-bounded, so we leave them alone to avoid regressing POD/PI.
NATIVE_IMAGE_MAX_DIM = 1500


def _cap(image, max_dim):
    from PIL import Image
    w, h = image.size
    if max(w, h) > max_dim:
        s = max_dim / max(w, h)
        return image.resize((int(w * s), int(h * s)), Image.LANCZOS)
    return image


def best_ocr_image(file_path: Path, dpi: int):
    """Pick the best raster to OCR: native embedded scan if the PDF wraps one,
    else a rendered page, else the image file itself. Native scans are capped
    hard for memory safety; normal pages/JPGs pass through untouched."""
    native = embedded_fullpage_image(file_path)
    if native is not None:
        return _cap(native, NATIVE_IMAGE_MAX_DIM)
    return load_page_image(file_path, dpi)


def pdf_text_layer(file_path: Path) -> str:
    """Embedded text of page 1 ('' if none / not a PDF). Born-digital PDFs carry
    the exact source text — no OCR, no memory, no guessing."""
    if file_path.suffix.lower() != ".pdf":
        return ""
    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(str(file_path))
        try:
            return pdf[0].get_textpage().get_text_range() or ""
        finally:
            pdf.close()
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# Engine A — PaddleOCR (memory-capped)
# ---------------------------------------------------------------------------
_PADDLE_ENGINE = None


def _get_paddle_engine():
    """Load PaddleOCR once per process and reuse it (the full-page pass and the
    zone-crop escalation share one model — no double load, no re-import crash)."""
    global _PADDLE_ENGINE
    if _PADDLE_ENGINE is None:
        # Memory-frugal Paddle for 8 GB hardware (set BEFORE importing paddle):
        #  - single CPU thread keeps per-process RAM low and predictable
        #  - oneDNN (mkldnn) OFF: it is the allocator that throws
        #    "could not create a memory object" / segfaults under RAM pressure
        os.environ.setdefault("OMP_NUM_THREADS", "1")
        os.environ.setdefault("FLAGS_allocator_strategy", "naive_best_fit")
        from paddleocr import PaddleOCR
        _PADDLE_ENGINE = PaddleOCR(use_angle_cls=True, lang="en", show_log=False,
                                   use_gpu=False, enable_mkldnn=False, cpu_threads=1)
    return _PADDLE_ENGINE


def _paddle_text(image) -> str:
    """One PaddleOCR pass on an image -> joined text. Memory-capped."""
    from PIL import Image
    w, h = image.size
    if max(w, h) > PADDLE_MAX_DIM:
        scale = PADDLE_MAX_DIM / max(w, h)
        img = image.convert("L").resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    else:
        img = image.convert("L")
    tmp = tempfile.NamedTemporaryFile(suffix=".jpg", delete=False)
    img.save(tmp, format="JPEG", quality=90)
    tmp.close()
    try:
        result = _get_paddle_engine().ocr(tmp.name.replace("\\", "/"), cls=True)
    finally:
        if os.path.exists(tmp.name):
            os.unlink(tmp.name)
    lines = []
    if result and result[0]:
        for item in result[0]:
            if item and len(item) >= 2:
                txt = item[1][0] if isinstance(item[1], (list, tuple)) else str(item[1])
                lines.append(txt)
    return "\n".join(lines)


def run_paddle(image, out: dict, extractor: str = ""):
    """Rotation-aware Paddle. PaddleOCR's angle_cls only handles 180° line flips,
    not a 90°-rotated PAGE — on a rotated table it reads the digits but scrambles
    reading order, so a label→number regex (e.g. 'PO No 1073') misses. So: try the
    upright pass first; if the labelled number isn't found AND the doc type uses a
    label extractor, retry at 90/270/180 and keep the orientation that resolves it.
    Extra rotations only fire when the upright pass fails — bounded cost."""
    try:
        text = _paddle_text(image)
        num = ""
        if extractor:
            num, _ = extract_number(text, extractor)
            if not num:
                for rot in (90, 270, 180):
                    rtext = _paddle_text(image.rotate(rot, expand=True))
                    rnum, _ = extract_number(rtext, extractor)
                    if rnum:
                        text, num = rtext, rnum
                        out["paddle_rot"] = rot
                        break
        out["paddle_text"] = text
        out["paddle_no"] = num
    except Exception as exc:
        out["paddle_error"] = str(exc)
        out["paddle_text"] = ""
        out["paddle_no"] = ""


# ---------------------------------------------------------------------------
# Paddle-only OCR on one image + zone-crop escalation
# (Tesseract and QR/confidence scoring removed — Excel-DB lookup is the cross-check)
# ---------------------------------------------------------------------------
def crop_zone(image, zone):
    """Crop the header region (fractional box) where the number sits."""
    if not zone:
        return image
    w, h = image.size
    l, t, r, b = zone
    box = (int(w * l), int(h * t), int(w * r), int(h * b))
    if box[2] - box[0] < 20 or box[3] - box[1] < 20:
        return image
    return image.crop(box)


def ocr_extract(image, cfg) -> dict:
    """Paddle-only OCR on one image (rotation-aware). Returns {number, paddle_error}.
    Tesseract removed: single engine halves RAM/time, and the Excel-DB lookup —
    not a second OCR guess — is now the cross-check on the extracted number."""
    shared: dict = {}
    run_paddle(image, shared, cfg["extractor"])
    num = shared.get("paddle_no") or extract_number(shared.get("paddle_text", ""), cfg["extractor"])[0]
    return {"number": num, "paddle_error": shared.get("paddle_error", "")}


def digital_text_result(doc_type: str, file_path: Path):
    """Born-digital PDF fast path. Returns a result dict if a number is found in
    the text layer; None otherwise (no text layer / no number) so the caller
    escalates to OCR. Paddle-free + memory-free -> runs in PARALLEL."""
    cfg = doc_type_config(doc_type)
    layer = pdf_text_layer(file_path)
    if len(layer.strip()) <= 50:
        return None
    num, src = extract_number(layer, cfg["extractor"])
    if num:
        return {
            "doc_type": doc_type.upper(), "number": num,
            "source": "digital_text_multi" if src == "order_list" else "digital_text",
            "status": "REVIEW", "paddle_error": "",
        }
    return None  # text but no number -> escalate to OCR (number may be in an image)


# ===========================================================================
# IMAGE ENGINE — the recognizer. PaddleOCR on ANY raster (a JPG/PNG file, OR an
# image handed over by the PDF engine). Rotation-aware + zone-crop escalation.
# Both the image-file path and the PDF-image path funnel through here, so OCR
# logic lives in exactly one place.
# ===========================================================================
def image_engine(image, cfg, source_tag: str = "image") -> dict:
    res = ocr_extract(image, cfg)                      # one rotation-aware Paddle pass
    src = source_tag
    if not res["number"] and cfg.get("zone"):          # escalate: high-res zone crop
        zres = ocr_extract(crop_zone(image, cfg["zone"]), cfg)
        if zres["number"]:
            res, src = zres, source_tag + "+zone"
    return {"number": res["number"], "source": src if res["number"] else "",
            "paddle_error": res.get("paddle_error", "")}


# ===========================================================================
# PDF ENGINE — handles .pdf. 1) real text layer? read it (no OCR). 2) otherwise
# it's a scanned image inside the PDF: pull that image out (or render the page)
# and HAND IT TO THE IMAGE ENGINE. This is the "PDF detects the image and gives
# it back to the Paddle/image engine" step.
# ===========================================================================
def pdf_engine(doc_type: str, file_path: Path, cfg: dict) -> dict:
    digital = digital_text_result(doc_type, file_path)
    if digital is not None:
        return digital
    image = best_ocr_image(file_path, cfg["render_dpi"])   # native embedded image, or rendered page
    eng = image_engine(image, cfg, "pdf_image")
    return {"doc_type": doc_type.upper(), "number": eng["number"],
            "source": eng["source"], "status": "REVIEW", "paddle_error": eng["paddle_error"]}


# ===========================================================================
# ROUTER (decision layer 1) — sniff the format, hand off to the right engine.
# Shared by all three doc types. A new input format = one new branch here.
# ===========================================================================
def process(doc_type: str, file_path: Path) -> dict:
    cfg = doc_type_config(doc_type)
    suffix = file_path.suffix.lower()

    if suffix == ".pdf":
        return pdf_engine(doc_type, file_path, cfg)

    if suffix in {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp"}:
        from PIL import Image, ImageOps
        image = ImageOps.exif_transpose(Image.open(file_path)).convert("RGB")
        eng = image_engine(image, cfg, "image")
        return {"doc_type": doc_type.upper(), "number": eng["number"],
                "source": eng["source"], "status": "REVIEW", "paddle_error": eng["paddle_error"]}

    return {"doc_type": doc_type.upper(), "number": "", "source": "",
            "status": "REVIEW", "paddle_error": f"unsupported format: {suffix}"}


def main():
    if len(sys.argv) < 3:
        print(json.dumps({"error": "usage: ocr_worker.py <DOC_TYPE> <file>"})); sys.exit(1)
    doc_type, file_path = sys.argv[1], Path(sys.argv[2])
    if not file_path.exists():
        print(json.dumps({"error": f"file not found: {file_path}"})); sys.exit(1)
    try:
        res = process(doc_type, file_path)
        # Surface a swallowed PaddleOCR failure as a real ERROR (not a silent
        # BLANK). Zero-false-negative rule: an OCR crash must be visible, never
        # disguised as "no number found".
        if not res.get("number") and res.get("paddle_error"):
            res["error"] = "paddle: " + str(res["paddle_error"])[:400]
        print(json.dumps(res))
    except Exception as exc:
        print(json.dumps({"error": str(exc)})); sys.exit(1)


if __name__ == "__main__":
    main()
