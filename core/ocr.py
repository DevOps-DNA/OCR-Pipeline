"""
OCR engine: image preprocessing, Tesseract calls, multi-mode staged OCR,
PDF conversion, and document preview utilities.
"""

import re
from pathlib import Path

import pytesseract
from pdf2image import convert_from_path, pdfinfo_from_path
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = None
    np = None

from core.config import OCR_ROTATIONS, normalize_processing_settings

# ---------------------------------------------------------------------------
# Image preprocessing
# ---------------------------------------------------------------------------

def resize_for_ocr(image: Image.Image, min_width: int = 1800, max_width: int = 2600) -> Image.Image:
    width, height = image.size
    if min_width <= width <= max_width:
        return image
    target_width = min_width if width < min_width else max_width
    scale = target_width / width
    return image.resize((target_width, int(height * scale)), Image.Resampling.LANCZOS)


def deskew_image_if_possible(image: Image.Image) -> Image.Image:
    if cv2 is None or np is None:
        return image
    arr = np.array(image)
    inverted = cv2.bitwise_not(arr)
    thresh = cv2.threshold(inverted, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
    coords = np.column_stack(np.where(thresh > 0))
    if len(coords) < 100:
        return image
    angle = cv2.minAreaRect(coords)[-1]
    angle = -(90 + angle) if angle < -45 else -angle
    if abs(angle) < 0.5 or abs(angle) > 15:
        return image
    h, w = arr.shape[:2]
    matrix = cv2.getRotationMatrix2D((w // 2, h // 2), angle, 1.0)
    rotated = cv2.warpAffine(arr, matrix, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(rotated)


def preprocess_image_for_ocr(image: Image.Image, apply_threshold: bool = False) -> Image.Image:
    image = ImageOps.exif_transpose(image)
    image = image.convert("L")
    image = resize_for_ocr(image)
    image = ImageOps.autocontrast(image)
    image = ImageEnhance.Contrast(image).enhance(1.8)
    image = image.filter(ImageFilter.SHARPEN)
    if apply_threshold:
        image = image.point(lambda p: 255 if p > 165 else 0)
    return deskew_image_if_possible(image)


# ---------------------------------------------------------------------------
# Zone cropping
# ---------------------------------------------------------------------------

def crop_ocr_zones(image: Image.Image) -> list[tuple[str, Image.Image]]:
    w, h = image.size
    top_h = max(1, int(h * 0.30))
    top_right_left = int(w * 0.55)
    return [
        ("full", image),
        ("top_30", image.crop((0, 0, w, top_h))),
        ("top_right", image.crop((top_right_left, 0, w, top_h))),
    ]


def top_40_zone(image: Image.Image) -> Image.Image:
    w, h = image.size
    return image.crop((0, 0, w, max(1, int(h * 0.40))))


# ---------------------------------------------------------------------------
# Quality scoring
# ---------------------------------------------------------------------------

_QUALITY_PATTERNS = [
    r"\btax\s+invoice\b",
    r"\binvoice\s*(?:no|number|sr\.?no)\b",
    r"\bpurchase\s+order\b",
    r"\bsupply\s+order\b",
    r"\bsupplier\s+issue\s+desk\b",
    r"\bcghs\b",
    r"\bhrf\b",
    r"\bgstin\b",
    r"\bcgst\b",
    r"\bsgst\b",
    r"\bhsn\b",
    r"\bDN\s*[/_\\\-\s]?\s*\d{2}\s*[-/_\\\s]\s*\d{2}\s*[-/_\\\s]\s*\d{3,5}\b",
    r"\b(?:SD|SI)\d{8,14}\b",
    r"\b(?:D?262000|261000)\d{6,}\b",
    r"\bKGMC\s*[/_\\-]\s*HRF\s*[/_\\-]\s*\d+",
    r"\bPGI\s*[/_\\-]\s*HRF",
    r"\bGPO\s*[:/_\\-]\s*\d{4}",
    r"\b242604\d{3,8}\b",
]


def ocr_quality_score(text: str, file_name: str = "") -> int:
    combined = f"{text}\n{file_name}"
    score = min(len(re.findall(r"[A-Za-z0-9]{3,}", combined)), 200)
    for pattern in _QUALITY_PATTERNS:
        if re.search(pattern, combined, flags=re.IGNORECASE):
            score += 35
    return score


# ---------------------------------------------------------------------------
# OCR pass variants
# ---------------------------------------------------------------------------

def ocr_single_image(
    image: Image.Image,
    file_name: str,
    rotation: int = 0,
    threshold: bool = False,
    zones: str = "full",
) -> dict:
    rotated = image.rotate(rotation, expand=True) if rotation else image
    prepared = preprocess_image_for_ocr(rotated, apply_threshold=threshold)

    if zones == "top":
        zone_list = [("top_40", top_40_zone(prepared))]
    elif zones == "all":
        zone_list = crop_ocr_zones(prepared)
    else:
        zone_list = [("full", prepared)]

    parts, calls = [], 0
    for name, zone_img in zone_list:
        parts.append(f"\n--- OCR {name} ---\n{pytesseract.image_to_string(zone_img)}")
        calls += 1

    text = "\n".join(parts)
    return {
        "text": text,
        "orientation": f"{rotation}{'-threshold' if threshold else ''}",
        "quality": ocr_quality_score(text, file_name),
        "calls": calls,
    }


def ocr_fast_page(image: Image.Image, file_name: str) -> dict:
    result = ocr_single_image(image, file_name, rotation=0, threshold=False, zones="full")
    result["mode"] = "fast"
    return result


def needs_number_zone_ocr(text: str, file_name: str) -> bool:
    # Inline import to avoid circular dependency at module load time.
    from core.rules import choose_invoice_number, choose_order_number
    invoice_no, _, _ = choose_invoice_number(text, file_name)
    order_no, _ = choose_order_number(text, file_name)
    return not invoice_no and not order_no


def ocr_deep_page(
    image: Image.Image,
    file_name: str,
    enable_rotation: bool = True,
    enable_threshold: bool = False,
) -> dict:
    rotations = [0, 90, 270, 180] if enable_rotation else [0]
    best = {"text": "", "orientation": "0", "quality": 0, "calls": 0, "mode": "deep"}
    total_calls = 0

    for rot in rotations:
        r = ocr_single_image(image, file_name, rotation=rot, threshold=False, zones="full")
        total_calls += r["calls"]
        if r["quality"] > best["quality"]:
            best = {**r, "mode": "deep"}

    if enable_threshold and best["quality"] < 80:
        for rot in rotations:
            r = ocr_single_image(image, file_name, rotation=rot, threshold=True, zones="full")
            total_calls += r["calls"]
            if r["quality"] > best["quality"]:
                best = {**r, "mode": "deep-threshold"}

    if needs_number_zone_ocr(best["text"], file_name):
        r = ocr_single_image(image, file_name, rotation=0, threshold=False, zones="all")
        total_calls += r["calls"]
        combined = f"{best['text']}\n{r['text']}"
        combined_quality = ocr_quality_score(combined, file_name)
        if combined_quality >= best["quality"]:
            best = {
                "text": combined,
                "orientation": f"{best['orientation']}; zones",
                "quality": combined_quality,
                "calls": r["calls"],
                "mode": "deep-zones",
            }

    best["calls"] = total_calls
    return best


def ocr_rotated_page(image: Image.Image, file_name: str = "") -> dict:
    best = {"text": "", "orientation": 0, "quality": 0}
    for rotation in OCR_ROTATIONS:
        rotated = image.rotate(rotation, expand=True) if rotation else image
        for threshold_mode in [False, True]:
            prepared = preprocess_image_for_ocr(rotated, apply_threshold=threshold_mode)
            zone_text = []
            for zone_name, zone_img in crop_ocr_zones(prepared):
                try:
                    zone_text.append(f"\n--- OCR {zone_name} ---\n{pytesseract.image_to_string(zone_img)}")
                except Exception:
                    continue
            text = "\n".join(zone_text)
            quality = ocr_quality_score(text, file_name)
            label = f"{rotation}{'-threshold' if threshold_mode else ''}"
            if quality > best["quality"]:
                best = {"text": text, "orientation": label, "quality": quality}
    return best


# ---------------------------------------------------------------------------
# File-level OCR entry points
# ---------------------------------------------------------------------------

def ocr_image_file_with_metadata(file_path: Path, settings=None, deep: bool = False) -> dict:
    settings = normalize_processing_settings(settings)
    image = Image.open(file_path)
    if deep or settings["processing_mode"] == "Deep Mode":
        result = ocr_deep_page(
            image,
            file_path.name,
            enable_rotation=settings["enable_rotation_ocr"],
            enable_threshold=settings["enable_threshold_ocr"] or settings["processing_mode"] == "Deep Mode",
        )
    else:
        result = ocr_fast_page(image, file_path.name)
    return {
        "text": result["text"],
        "orientation": str(result["orientation"]),
        "quality": result["quality"],
        "calls": result["calls"],
        "mode": result["mode"],
    }


def ocr_image_file(file_path: Path) -> str:
    return ocr_image_file_with_metadata(file_path)["text"]


def pdf_page_limit_to_int(settings: dict, deep: bool = False):
    if settings.get("deep_scan_all_pdf_pages") or settings.get("pdf_page_limit") == "All":
        return None
    if not deep:
        return 1
    if settings["processing_mode"] == "Balanced Mode":
        return min(int(settings.get("pdf_page_limit") or 1), 2)
    return int(settings.get("pdf_page_limit") or 1)


def ocr_pdf_file_with_metadata(file_path: Path, settings=None, deep: bool = False) -> dict:
    settings = normalize_processing_settings(settings)
    page_limit = pdf_page_limit_to_int(settings, deep=deep)
    dpi = 220 if deep else 180
    pages = convert_from_path(str(file_path), dpi=dpi, first_page=1, last_page=page_limit)
    page_texts, orientations, qualities, modes = [], [], [], []
    total_calls = 0

    for i, page in enumerate(pages, start=1):
        if deep or settings["processing_mode"] == "Deep Mode":
            r = ocr_deep_page(
                page,
                file_path.name,
                enable_rotation=settings["enable_rotation_ocr"],
                enable_threshold=settings["enable_threshold_ocr"] or settings["processing_mode"] == "Deep Mode",
            )
        else:
            r = ocr_fast_page(page, file_path.name)
        page_texts.append(r["text"])
        orientations.append(f"p{i}:{r['orientation']}")
        qualities.append(r["quality"])
        total_calls += r["calls"]
        modes.append(r["mode"])

    return {
        "text": "\n".join(page_texts),
        "orientation": "; ".join(orientations),
        "quality": max(qualities) if qualities else 0,
        "calls": total_calls,
        "mode": "+".join(dict.fromkeys(modes)) if modes else "none",
    }


def ocr_pdf_file(file_path: Path) -> str:
    return ocr_pdf_file_with_metadata(file_path)["text"]


def extract_text_with_metadata(file_path: Path, settings=None, deep: bool = False) -> dict:
    if file_path.suffix.lower() == ".pdf":
        return ocr_pdf_file_with_metadata(file_path, settings=settings, deep=deep)
    return ocr_image_file_with_metadata(file_path, settings=settings, deep=deep)


def extract_text(file_path: Path) -> str:
    return extract_text_with_metadata(file_path)["text"]


# ---------------------------------------------------------------------------
# Preview utilities (used by the Streamlit review UI)
# ---------------------------------------------------------------------------

def get_pdf_page_count(file_path: Path) -> int:
    try:
        return int(pdfinfo_from_path(str(file_path)).get("Pages", 1))
    except Exception:
        return 1


def load_preview_image(file_path: Path, page_number: int = 1):
    try:
        if file_path.suffix.lower() == ".pdf":
            pages = convert_from_path(str(file_path), dpi=100, first_page=page_number, last_page=page_number)
            return pages[0] if pages else None
        return ImageOps.exif_transpose(Image.open(file_path))
    except Exception:
        return None
