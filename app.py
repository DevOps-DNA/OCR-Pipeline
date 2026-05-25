import hashlib
import io
import json
import re
import shutil
import time
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd
import pytesseract
import streamlit as st
from pdf2image import convert_from_path, pdfinfo_from_path
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

try:
    import cv2
    import numpy as np
except ImportError:
    cv2 = None
    np = None


# ---------------------------------------------------------------------------
# Folder configuration
# ---------------------------------------------------------------------------

APP_ROOT = Path(__file__).resolve().parent
DEFAULT_INPUT_DIR = APP_ROOT / "01_Input_Files"
AUTO_LABELLED_DIR = APP_ROOT / "Auto_Labelled"
REVIEW_DIR = APP_ROOT / "03_Review_Required"
EXCEL_DIR = APP_ROOT / "04_Output_Excel"
BACKUP_DIR = APP_ROOT / "05_Backup_Originals"
CACHE_DIR = APP_ROOT / "06_OCR_Cache"
FINAL_APPROVED_DIR = APP_ROOT / "Final_Approved"

# Kept as a compatibility alias for older helper names and older deployments.
PROCESSED_DIR = AUTO_LABELLED_DIR

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf"}
REVIEW_CONFIDENCE_LIMIT = 70
OCR_ROTATIONS = [0, 90, 180, 270]
OUTPUT_COLUMNS = [
    "Original File Name",
    "New File Name",
    "Document Type",
    "Template Detected",
    "Extracted Invoice No",
    "Extracted Order No",
    "Extracted PO No",
    "Extracted Date",
    "Customer/Hospital",
    "Primary Number Used",
    "Number Source",
    "Classification Rule Used",
    "PO Indicator Found",
    "POD Indicator Found",
    "Invoice Indicator Found",
    "Orientation Used",
    "OCR Quality Score",
    "Processing Mode",
    "OCR Mode Used",
    "OCR Calls Count",
    "Processing Time Seconds",
    "Early Stop Used",
    "Cache Used",
    "Confidence",
    "Status",
    "Remarks",
    "Batch ID",
]


def ensure_project_folders() -> None:
    """Create required folders if they do not already exist."""
    for folder in [
        DEFAULT_INPUT_DIR,
        AUTO_LABELLED_DIR,
        REVIEW_DIR,
        EXCEL_DIR,
        BACKUP_DIR,
        CACHE_DIR,
        FINAL_APPROVED_DIR,
    ]:
        folder.mkdir(parents=True, exist_ok=True)


def create_batch_id() -> str:
    """Create a readable batch identifier for one processing run."""
    return f"Batch_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


def batch_auto_labelled_dir(batch_id: str) -> Path:
    """Return the auto-labelled holding folder for a batch."""
    return AUTO_LABELLED_DIR / batch_id


def batch_processed_dir(batch_id: str) -> Path:
    """Compatibility wrapper for the auto-labelled batch folder."""
    return batch_auto_labelled_dir(batch_id)


def batch_review_dir(batch_id: str) -> Path:
    """Return the review folder for a batch."""
    return REVIEW_DIR / batch_id


def batch_final_approved_dir(batch_id: str) -> Path:
    """Return the final approved folder for a batch."""
    return FINAL_APPROVED_DIR / batch_id


def batch_mapping_path(batch_id: str) -> Path:
    """Return the Excel mapping path for a batch."""
    return EXCEL_DIR / f"{batch_id}_mapping.xlsx"


def ensure_batch_folders(batch_id: str) -> None:
    """Create workflow folders for a batch."""
    batch_auto_labelled_dir(batch_id).mkdir(parents=True, exist_ok=True)
    batch_review_dir(batch_id).mkdir(parents=True, exist_ok=True)
    batch_final_approved_dir(batch_id).mkdir(parents=True, exist_ok=True)


def count_supported_files(folder: Path) -> int:
    """Count supported documents in one folder."""
    return len(find_supported_files(folder))


def count_excel_files(folder: Path) -> int:
    """Count Excel mapping files in an output folder."""
    return len(list(folder.glob("*.xlsx"))) if folder.exists() else 0


def list_batch_ids() -> list[str]:
    """List known batch ids from processed/review folders and mapping files."""
    batch_ids = set()
    for root in [AUTO_LABELLED_DIR, REVIEW_DIR, FINAL_APPROVED_DIR]:
        if root.exists():
            batch_ids.update(path.name for path in root.iterdir() if path.is_dir() and path.name.startswith("Batch_"))
    if EXCEL_DIR.exists():
        for excel_path in EXCEL_DIR.glob("Batch_*_mapping.xlsx"):
            batch_ids.add(excel_path.name.removesuffix("_mapping.xlsx"))
    return sorted(batch_ids, reverse=True)


def clear_folder_files(folder: Path, extensions: Optional[set[str]] = None) -> int:
    """Delete files from a controlled app folder without deleting the folder itself."""
    if not folder.exists() or not folder.is_dir():
        return 0

    removed = 0
    for file_path in folder.iterdir():
        if file_path.is_file() and (extensions is None or file_path.suffix.lower() in extensions):
            file_path.unlink()
            removed += 1
    return removed


def check_ocr_setup(files: list[Path]) -> tuple[bool, list[str]]:
    """
    Check whether required OCR command-line tools are installed.

    pytesseract is only the Python bridge. The separate Tesseract OCR program
    must also be installed and available in PATH. PDF files also need Poppler.
    """
    missing_tools = []

    if files and shutil.which("tesseract") is None:
        missing_tools.append("Tesseract OCR is not installed or is not in PATH.")

    has_pdf = any(file_path.suffix.lower() == ".pdf" for file_path in files)
    if has_pdf and shutil.which("pdftoppm") is None:
        missing_tools.append("Poppler is not installed or is not in PATH. PDF files need Poppler.")

    return not missing_tools, missing_tools


# ---------------------------------------------------------------------------
# OCR helpers
# ---------------------------------------------------------------------------

def resize_for_ocr(image: Image.Image, min_width: int = 1800, max_width: int = 2600) -> Image.Image:
    """Resize camera images into an OCR-friendly width range."""
    width, height = image.size

    if min_width <= width <= max_width:
        return image

    target_width = min_width if width < min_width else max_width
    scale = target_width / width
    new_size = (target_width, int(height * scale))
    return image.resize(new_size, Image.Resampling.LANCZOS)


def deskew_image_if_possible(image: Image.Image) -> Image.Image:
    """
    Straighten a tilted image when OpenCV is available.

    Deskewing is optional because the app should still run even if OpenCV is
    not installed. The rest of the preprocessing still helps OCR.
    """
    if cv2 is None or np is None:
        return image

    image_array = np.array(image)
    inverted = cv2.bitwise_not(image_array)
    threshold = cv2.threshold(inverted, 0, 255, cv2.THRESH_BINARY | cv2.THRESH_OTSU)[1]
    coordinates = np.column_stack(np.where(threshold > 0))

    if len(coordinates) < 100:
        return image

    angle = cv2.minAreaRect(coordinates)[-1]
    if angle < -45:
        angle = -(90 + angle)
    else:
        angle = -angle

    if abs(angle) < 0.5 or abs(angle) > 15:
        return image

    height, width = image_array.shape[:2]
    center = (width // 2, height // 2)
    matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    rotated = cv2.warpAffine(
        image_array,
        matrix,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )
    return Image.fromarray(rotated)


def preprocess_image_for_ocr(image: Image.Image, apply_threshold: bool = False) -> Image.Image:
    """
    Prepare scanned pages and camera photos before OCR.

    The app converts to grayscale, enlarges smaller images, increases contrast,
    and deskews when optional OpenCV support is available.
    """
    image = ImageOps.exif_transpose(image)
    image = image.convert("L")
    image = resize_for_ocr(image)
    image = ImageOps.autocontrast(image)
    image = ImageEnhance.Contrast(image).enhance(1.8)
    image = image.filter(ImageFilter.SHARPEN)
    if apply_threshold:
        image = image.point(lambda pixel: 255 if pixel > 165 else 0)
    image = deskew_image_if_possible(image)
    return image


def crop_ocr_zones(image: Image.Image) -> list[tuple[str, Image.Image]]:
    """Return full-page and header zones for extra OCR passes."""
    width, height = image.size
    top_height = max(1, int(height * 0.30))
    top_right_left = int(width * 0.55)

    return [
        ("full", image),
        ("top_30", image.crop((0, 0, width, top_height))),
        ("top_right", image.crop((top_right_left, 0, width, top_height))),
    ]


def top_40_zone(image: Image.Image) -> Image.Image:
    """Return a header crop for quick number/template recovery."""
    width, height = image.size
    return image.crop((0, 0, width, max(1, int(height * 0.40))))


def ocr_quality_score(text: str, file_name: str = "") -> int:
    """
    Score OCR quality using readable words plus known document signals.

    This lets the app choose the best rotation for sideways scans/screenshots.
    """
    combined_text = f"{text}\n{file_name}"
    words = re.findall(r"[A-Za-z0-9]{3,}", combined_text)
    score = min(len(words), 200)

    quality_patterns = [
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

    for pattern in quality_patterns:
        if re.search(pattern, combined_text, flags=re.IGNORECASE):
            score += 35

    return score


def ocr_rotated_page(image: Image.Image, file_name: str = "") -> dict:
    """Run OCR at four rotations and return the highest-quality result."""
    best_result = {"text": "", "orientation": 0, "quality": 0}

    for rotation in OCR_ROTATIONS:
        rotated = image.rotate(rotation, expand=True) if rotation else image
        for threshold_mode in [False, True]:
            prepared = preprocess_image_for_ocr(rotated, apply_threshold=threshold_mode)
            zone_text = []

            for zone_name, zone_image in crop_ocr_zones(prepared):
                try:
                    zone_text.append(f"\n--- OCR {zone_name} ---\n{pytesseract.image_to_string(zone_image)}")
                except Exception:
                    continue

            text = "\n".join(zone_text)
            quality = ocr_quality_score(text, file_name)
            orientation_label = f"{rotation}{'-threshold' if threshold_mode else ''}"

            if quality > best_result["quality"]:
                best_result = {"text": text, "orientation": orientation_label, "quality": quality}

    return best_result


def ocr_single_image(image: Image.Image, file_name: str, rotation: int = 0, threshold: bool = False, zones: str = "full") -> dict:
    """Run one small OCR pass and report text, score, and call count."""
    rotated = image.rotate(rotation, expand=True) if rotation else image
    prepared = preprocess_image_for_ocr(rotated, apply_threshold=threshold)
    selected_zones = [("full", prepared)]

    if zones == "top":
        selected_zones = [("top_40", top_40_zone(prepared))]
    elif zones == "all":
        selected_zones = crop_ocr_zones(prepared)

    text_parts = []
    calls = 0
    for zone_name, zone_image in selected_zones:
        text_parts.append(f"\n--- OCR {zone_name} ---\n{pytesseract.image_to_string(zone_image)}")
        calls += 1

    text = "\n".join(text_parts)
    return {
        "text": text,
        "orientation": f"{rotation}{'-threshold' if threshold else ''}",
        "quality": ocr_quality_score(text, file_name),
        "calls": calls,
    }


def ocr_fast_page(image: Image.Image, file_name: str) -> dict:
    """Fast default OCR: one orientation, no threshold, full page only."""
    result = ocr_single_image(image, file_name, rotation=0, threshold=False, zones="full")
    result["mode"] = "fast"
    return result


def needs_number_zone_ocr(text: str, file_name: str) -> bool:
    """Use header zones only when numbers are still missing."""
    invoice_no, _, _ = choose_invoice_number(text, file_name)
    order_no, _ = choose_order_number(text, file_name)
    return not invoice_no and not order_no


def ocr_deep_page(image: Image.Image, file_name: str, enable_rotation: bool = True, enable_threshold: bool = False) -> dict:
    """
    Deep OCR, but staged: full-page rotations first, zones only if number is missing.
    """
    rotations = [0, 90, 270, 180] if enable_rotation else [0]
    best_result = {"text": "", "orientation": "0", "quality": 0, "calls": 0, "mode": "deep"}
    total_calls = 0

    for rotation in rotations:
        result = ocr_single_image(image, file_name, rotation=rotation, threshold=False, zones="full")
        total_calls += result["calls"]
        if result["quality"] > best_result["quality"]:
            best_result = {**result, "mode": "deep"}

    if enable_threshold and best_result["quality"] < 80:
        for rotation in rotations:
            result = ocr_single_image(image, file_name, rotation=rotation, threshold=True, zones="full")
            total_calls += result["calls"]
            if result["quality"] > best_result["quality"]:
                best_result = {**result, "mode": "deep-threshold"}

    if needs_number_zone_ocr(best_result["text"], file_name):
        result = ocr_single_image(image, file_name, rotation=0, threshold=False, zones="all")
        total_calls += result["calls"]
        combined_text = f"{best_result['text']}\n{result['text']}"
        combined_quality = ocr_quality_score(combined_text, file_name)
        if combined_quality >= best_result["quality"]:
            best_result = {
                "text": combined_text,
                "orientation": f"{best_result['orientation']}; zones",
                "quality": combined_quality,
                "calls": result["calls"],
                "mode": "deep-zones",
            }

    best_result["calls"] = total_calls
    return best_result


def default_processing_settings() -> dict:
    """Default Streamlit-safe processing settings."""
    return {
        "processing_mode": "Balanced Mode",
        "pdf_page_limit": "1",
        "deep_scan_all_pdf_pages": False,
        "enable_threshold_ocr": False,
        "enable_rotation_ocr": True,
    }


def normalize_processing_settings(settings=None) -> dict:
    """Merge partial settings with defaults."""
    merged = default_processing_settings()
    if settings:
        merged.update(settings)
    return merged


def ocr_image_file_with_metadata(file_path: Path, settings=None, deep: bool = False) -> dict:
    """Extract text from an image with staged OCR metadata."""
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
    """Extract text from a JPG, JPEG, or PNG image file."""
    return ocr_image_file_with_metadata(file_path)["text"]


def pdf_page_limit_to_int(settings: dict, deep: bool = False):
    """Resolve PDF page limit from mode/settings."""
    if settings.get("deep_scan_all_pdf_pages") or settings.get("pdf_page_limit") == "All":
        return None

    if not deep:
        return 1

    if settings["processing_mode"] == "Balanced Mode":
        return min(int(settings.get("pdf_page_limit") or 1), 2)

    return int(settings.get("pdf_page_limit") or 1)


def ocr_pdf_file_with_metadata(file_path: Path, settings=None, deep: bool = False) -> dict:
    """Convert only needed PDF pages and run staged OCR."""
    settings = normalize_processing_settings(settings)
    page_limit = pdf_page_limit_to_int(settings, deep=deep)
    last_page = page_limit if page_limit is not None else None
    dpi = 180 if not deep else 220
    pages = convert_from_path(str(file_path), dpi=dpi, first_page=1, last_page=last_page)
    page_text = []
    orientations = []
    quality_scores = []
    total_calls = 0
    modes = []

    for page_number, page in enumerate(pages, start=1):
        if deep or settings["processing_mode"] == "Deep Mode":
            result = ocr_deep_page(
                page,
                file_path.name,
                enable_rotation=settings["enable_rotation_ocr"],
                enable_threshold=settings["enable_threshold_ocr"] or settings["processing_mode"] == "Deep Mode",
            )
        else:
            result = ocr_fast_page(page, file_path.name)

        page_text.append(result["text"])
        orientations.append(f"p{page_number}:{result['orientation']}")
        quality_scores.append(result["quality"])
        total_calls += result["calls"]
        modes.append(result["mode"])

    return {
        "text": "\n".join(page_text),
        "orientation": "; ".join(orientations),
        "quality": max(quality_scores) if quality_scores else 0,
        "calls": total_calls,
        "mode": "+".join(dict.fromkeys(modes)) if modes else "none",
    }


def ocr_pdf_file(file_path: Path) -> str:
    """Convert each PDF page to an image and run OCR on every page."""
    return ocr_pdf_file_with_metadata(file_path)["text"]


def extract_text_with_metadata(file_path: Path, settings=None, deep: bool = False) -> dict:
    """Choose the right OCR method and include orientation/quality metadata."""
    extension = file_path.suffix.lower()

    if extension == ".pdf":
        return ocr_pdf_file_with_metadata(file_path, settings=settings, deep=deep)

    return ocr_image_file_with_metadata(file_path, settings=settings, deep=deep)


def extract_text(file_path: Path) -> str:
    """Choose the right OCR method based on the file extension."""
    return extract_text_with_metadata(file_path)["text"]


# ---------------------------------------------------------------------------
# Rule-based document understanding
# ---------------------------------------------------------------------------

DOCUMENT_RULES = {
    "Purchase Invoice": [
        "invoice",
        "tax invoice",
        "invoice no",
        "invoice number",
        "bill no",
        "gstin",
        "amount payable",
    ],
    "POD": [
        "proof of delivery",
        "pod",
        "delivered",
        "delivery challan",
        "receiver signature",
        "received by",
        "goods received",
    ],
    "Purchase Order": [
        "purchase order",
        "po no",
        "po number",
        "p.o. no",
        "order number",
        "indent date",
        "indent detail",
        "supplier issue",
        "buyer",
        "vendor",
        "order date",
    ],
}

POD_RECEIVING_INDICATORS = [
    "received by",
    "has been received",
    "received with thanks",
    "received the goods",
    "goods received",
    "material received",
    "items received",
    "received in good condition",
    "receiver signature",
    "recipient signature",
    "customer signature",
    "receiver sign",
    "hospital stamp",
    "customer stamp",
    "stamp",
    "seal",
    "acknowledged",
    "acknowledgement",
    "acknowledgment",
    "delivery received",
    "proof of delivery",
    "drugs in good condition",
    "rates verified",
    "batch verified",
    "qty verified",
    "quantity verified",
    "customer stamp",
    "hospital stamp",
    "signature",
    "verified",
    "received and rates verified",
    "checked and verified",
]

SUPPLIER_ORIGIN_PATTERNS = [
    r"\bsun\s+pharma\s+distributors\s+ltd\b",
    r"\balembic\s+pharmaceuticals\b",
    r"\broche\b",
    r"\bmsd\b",
    r"\bbms\b",
    r"\bastrazeneca\b",
    r"\bnovartis\b",
    r"\bpfizer\b",
    r"\beli\s+lilly\b",
    r"\btakeda\b",
    r"\bsanofi\b",
    r"\bdr\.?\s+reddy\b",
    r"\blupin\b",
    r"\bmankind\b",
    r"\bcipla\b",
    r"\bzydus\b",
    r"\bemcure\b",
    r"\bbayer\b",
    r"\bgsk\b",
    r"\bboehringer\b",
    r"\breliance\s+life\s+sciences\b",
    r"\bnatco\b",
    r"\bbiocon\b",
    r"\babbott\b",
    r"\bbaxter\b",
    r"\bcfa\b",
    r"\bdistributor\b",
    r"\bmanufacturer\b",
]

KNOWN_CUSTOMER_PATTERNS = [
    ("Revolving Fund", r"\b(?:revolving\s+fund|hrf)\b"),
    ("Tata Memorial Hospital", r"\b(?:tata\s+memorial|mahamana.*cancer|mpmmcc)\b"),
    ("CGHS Wellness Center", r"\bcghs\s+wellness\s+cent(?:er|re)\b"),
    ("AD Office", r"\bad\s+office\b"),
    ("CGHS", r"\bcghs\b|\bcentral\s+government\s+health\s+scheme\b"),
    ("KGMU", r"\bkgmu\b|\bking\s+george"),
    ("KGMC", r"\bkgmc\b"),
    ("SGPGI", r"\bsgpgi\b"),
    ("PGI", r"\bpgi\b"),
    ("GHL", r"\bghl\b"),
    ("Yashoda", r"\byashoda\b"),
    ("Max", r"\bmax\b"),
    ("Medanta", r"\bmedanta\b"),
]

SUSPICIOUS_NUMBERS = {
    "party",
    "petrio1",
    "petrio2",
    "petri01",
    "petri02",
    "challan",
    "order",
    "number",
    "date",
    "action",
    "finalissue",
    "supplier",
    "dnassociates",
    "unknown",
}

PO_TITLE_PATTERNS = [
    r"\bpurchase\s+order\b",
    r"\bsupply\s+order\b",
    r"\bhospital\s+order\b",
    r"\border\s+copy\b",
    r"\bsupply\s+order\s+no\.?\b",
    r"\bpurchase\s+order\s+no\.?\b",
    r"\bpo\s+no\.?\b",
    r"\bp\.?\s*o\.?\s*no\.?\b",
    r"\bwork\s+order\b",
    r"\brate\s+contract\s+order\b",
]

PO_NUMBER_PATTERNS = [
    r"\bKGMC\s*[/_\\-]\s*HRF\s*[/_\\-]\s*\d{2,6}\b",
    r"\bPGI\s*[/_\\-]\s*HRF\s*[/_\\-]\s*Med\s*[-/_\\]?\s*\d{2,6}\s*[/_\\-]\s*\d{4}\s*[-/_\\]\s*\d{2}\s*[/_\\-]\s*\d{3,8}\b",
    r"\bHRF\s*[/_\\-]\s*GPO\s*[:/_\\-]\s*\d{4}\s*[/_\\-]\s*\d{3,8}\b",
    r"\bGPO\s*[:/_\\-]\s*\d{4}\s*[/_\\-]\s*\d{3,8}\b",
    r"\b242604\d{3,8}\b",
    r"\bD?262000\d{6,}\b",
    r"\b261000\d{6,}\b",
]

DN_INVOICE_PATTERNS = [
    r"\b(?:DN|DNI|ON)\s*[/_\\\-\s]?\s*(\d{2})\s*[-/_\\\s]\s*(\d{2})\s*[-/_\\\s]\s*(\d{3,5})\b",
]

GENERAL_INVOICE_PATTERNS = [
    r"\b(?:invoice|inv)\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
    r"\binvoice\s*sr\.?\s*no\.?\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
    r"\btax\s*invoice\s*no\.?\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
    r"\bbill\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
]

SUPPLIER_INVOICE_PATTERNS = [
    r"\bSD\d{8,14}\b",
    r"\bSI\d{8,14}\b",
]

TEMPLATE_PATTERNS = {
    "DN Associates Invoice / DN POD": [
        r"\bdn\s*associates\b",
        r"\bdnassociates\b",
        r"\bdn\s*associates\s+india\s+pvt",
        r"\btax\s+invoice\b",
        r"\binvoice\s+no\b",
        r"\bgstin\b",
        r"\bhsn\s*/?\s*sac\b",
        r"\bbill\s+to\b",
        r"\bship\s+to\b",
    ],
    "CGHS / AD Office Supplier Issue Desk": [
        r"\bsupplier\s+issue\s+desk\b",
        r"\bcentral\s+government\s+health\s+scheme\b",
        r"\bcghs\b",
        r"\bad\s+office\b",
        r"\bministry\s+of\s+health\b",
        r"\bpatient\s+wise\s+indent\s+detail",
        r"\border\s+number\b",
        r"\bindent\s+date\b",
        r"\bfinal\s+issue\b",
        r"\bsupplied\s+details\s+cart\b",
        r"\bdelivery\s+location\b",
        r"\bmsd\s+distribution\s+counter\b",
    ],
    "Sun Pharma Distributor Invoice": [
        r"\bsun\s+pharma\s+distributors\s+ltd\b",
        r"\boriginal\s+for\s+buyer\b",
        r"\btax\s+invoice\s+no\b",
        r"\bSD\d{8,14}\b",
        r"\bcustomer\s+name\s*:\s*d\s*n\s+associates\b",
        r"\brecipient\b",
        r"\bbilled\s+to\b",
        r"\bconsignee\b",
        r"\bshipped\s+to\b",
    ],
    "Alembic Supplier Invoice": [
        r"\balembic\s+pharmaceuticals\s+limited\b",
        r"\balembic\b",
        r"\binvoice\s+sr\.?\s*no\b",
        r"\bSI\d{8,14}\b",
        r"\bship\s+to\s+d\s*n\s+associates\b",
        r"\bbill\s+to\s+d\s*n\s+associates\b",
    ],
    "Hospital Order / HRF / GPO": [
        r"\bpurchase\s+order\b",
        r"\bsupply\s+order\b",
        r"\bhospital\s+order\b",
        r"\border\s+copy\b",
        r"\bhrf\b",
        r"\bkgmc\s*/?\s*hrf\b",
        r"\bpgi\s*/?\s*hrf\b",
        r"\bpgi\s*/?\s*hrf\s*/?\s*med\b",
        r"\bhrf\s*/?\s*gpo\b",
        r"\bgpo\s*:",
        r"\brate\s+contract\s+order\b",
        r"\bwork\s+order\b",
    ],
    "Numeric Hospital / Corporate PO": [
        r"\b261000\d{6,}\b",
        r"\b262000\d{6,}\b",
        r"\bD262\d{6,}\b",
        r"\border\s+number\b",
        r"\bpurchase\s+order\b",
        r"\bsupply\s+order\b",
    ],
    "Generic Supplier Invoice": [
        r"\btax\s+invoice\b",
        r"\binvoice\s+no\b",
        r"\binv\s+no\b",
        r"\binvoice\s+sr\.?\s*no\b",
        r"\bgstin\b",
        r"\bhsn\b",
        r"\bcgst\b",
        r"\bsgst\b",
        r"\bigst\b",
        r"\btaxable\b",
        r"\boriginal\s+for\s+(?:buyer|recipient)\b",
    ],
}


def filename_search_text(file_name: str) -> str:
    """Make file names searchable as if separators were spaces/slashes."""
    stem = Path(file_name).stem
    return re.sub(r"[_]+", "/", stem)


def normalize_extracted_number(value: str) -> str:
    """Clean OCR/file-name number fragments without making them file-safe yet."""
    value = re.sub(r"\s+", "", value or "")
    value = value.strip(":-#.,_ ")
    return value


def canonical_dn_invoice(year_a: str, year_b: str, serial: str) -> str:
    """Convert DN/DNI/ON invoice variants to the company DN invoice format."""
    return f"DN/{year_a}-{year_b}/{serial}"


def dn_invoice_sort_key(invoice_no: str) -> tuple[int, int]:
    """Prefer complete-looking DN invoice candidates."""
    match = re.search(r"/(\d{3,5})$", invoice_no)
    serial_length = len(match.group(1)) if match else 0
    return serial_length, len(invoice_no)


def find_dn_invoice_candidates(text: str) -> list[str]:
    """Find DN-style invoice numbers in OCR text or file names."""
    candidates = []
    for pattern in DN_INVOICE_PATTERNS:
        for match in re.finditer(pattern, text or "", flags=re.IGNORECASE):
            year_a, year_b, serial = match.groups()
            candidates.append(canonical_dn_invoice(year_a, year_b, serial))

    return sorted(set(candidates), key=dn_invoice_sort_key, reverse=True)


def find_general_invoice_candidates(text: str) -> list[str]:
    """Find non-DN invoice numbers using invoice labels."""
    candidates = []
    for pattern in SUPPLIER_INVOICE_PATTERNS:
        for match in re.finditer(pattern, text or "", flags=re.IGNORECASE):
            candidates.append(match.group(0).upper())

    for pattern in GENERAL_INVOICE_PATTERNS:
        for match in re.finditer(pattern, text or "", flags=re.IGNORECASE):
            candidate = normalize_extracted_number(match.group(1))
            if candidate and not is_suspicious_number(candidate):
                candidates.append(candidate.upper() if re.match(r"^(?:SD|SI)\d+", candidate, flags=re.IGNORECASE) else candidate)

    return candidates


def choose_invoice_number(ocr_text: str, file_name: str) -> tuple[str, str, str]:
    """
    Choose the best invoice number and report its source.

    File-name DN numbers are preferred when they are clearer than OCR, because
    previous app runs may already have captured the complete number.
    """
    file_text = filename_search_text(file_name)
    file_dn_candidates = find_dn_invoice_candidates(file_text)
    ocr_dn_candidates = find_dn_invoice_candidates(ocr_text)

    if file_dn_candidates and ocr_dn_candidates:
        best_file = file_dn_candidates[0]
        best_ocr = ocr_dn_candidates[0]
        file_serial = best_file.rsplit("/", 1)[-1]
        ocr_serial = best_ocr.rsplit("/", 1)[-1]

        if best_file == best_ocr:
            return best_ocr, "OCR+FileName", ""

        if file_serial.startswith(ocr_serial) and len(file_serial) > len(ocr_serial):
            return best_file, "OCR+FileName", f"Corrected truncated OCR invoice number {best_ocr} using file name"

        return best_file, "FileName", f"Used file-name invoice number instead of OCR value {best_ocr}"

    if file_dn_candidates:
        return file_dn_candidates[0], "FileName", "Invoice number found in file name"

    if ocr_dn_candidates:
        return ocr_dn_candidates[0], "OCR", ""

    general_ocr = find_general_invoice_candidates(ocr_text)
    if general_ocr:
        return general_ocr[0], "OCR", ""

    general_file = find_general_invoice_candidates(file_text)
    if general_file:
        return general_file[0], "FileName", "Invoice number found in file name"

    return "", "", ""


def is_suspicious_number(value: str) -> bool:
    """Reject obvious OCR words that are not real document numbers."""
    cleaned = re.sub(r"[^A-Za-z0-9]", "", value or "").lower()

    if cleaned in SUSPICIOUS_NUMBERS:
        return True

    return bool(re.fullmatch(r"[A-Za-z]{3,}", cleaned)) and not cleaned.startswith(("dn", "dni", "inv", "kgmc", "pgi", "gpo"))


def detect_po_indicators(text: str, file_name: str) -> tuple[bool, str]:
    """Detect strong Purchase Order / Hospital Order / Supply Order signals."""
    combined_text = f"{text}\n{file_name}\n{filename_search_text(file_name)}"
    found = []

    for pattern in PO_TITLE_PATTERNS + PO_NUMBER_PATTERNS:
        match = re.search(pattern, combined_text, flags=re.IGNORECASE)
        if match:
            found.append(match.group(0).strip())

    return bool(found), "; ".join(dict.fromkeys(found))


def detect_template(text: str, file_name: str) -> tuple[str, str, int]:
    """
    Detect known document templates before generic classification.

    The template layer is intentionally conservative: it requires multiple
    indicators for text-heavy templates, or a strong number pattern for order
    and supplier invoice templates.
    """
    combined_text = f"{text}\n{file_name}\n{filename_search_text(file_name)}"
    template_scores = {}
    template_hits = {}

    for template_name, patterns in TEMPLATE_PATTERNS.items():
        hits = []
        for pattern in patterns:
            match = re.search(pattern, combined_text, flags=re.IGNORECASE | re.DOTALL)
            if match:
                hits.append(match.group(0).strip())

        template_scores[template_name] = len(hits)
        template_hits[template_name] = "; ".join(dict.fromkeys(hits))

    cghs_specific = re.search(
        r"\bsupplier\s+issue\s+desk\b|\bpatient\s+wise\s+indent\b|\bfinal\s+issue\b|"
        r"\bsupplied\s+details\s+cart\b|\bmsd\s+distribution\s+counter\b|\bad\s+office\b|"
        r"\b242604\d{3,8}\b",
        combined_text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    cghs_order_filename = re.search(r"\bcghs\b.*\border\b|\border\b.*\bcghs\b", file_name, flags=re.IGNORECASE) is not None
    if (template_scores["CGHS / AD Office Supplier Issue Desk"] >= 2 and cghs_specific) or cghs_order_filename:
        return "CGHS / AD Office Supplier Issue Desk", template_hits["CGHS / AD Office Supplier Issue Desk"], 100

    if template_scores["Sun Pharma Distributor Invoice"] >= 2 or re.search(r"\bSD\d{8,14}\b", combined_text, flags=re.IGNORECASE):
        return "Sun Pharma Distributor Invoice", template_hits["Sun Pharma Distributor Invoice"], 95

    if template_scores["Alembic Supplier Invoice"] >= 2 or re.search(r"\bSI\d{8,14}\b", combined_text, flags=re.IGNORECASE):
        return "Alembic Supplier Invoice", template_hits["Alembic Supplier Invoice"], 95

    if re.search(r"\b(?:D?262000|261000)\d{6,}\b", combined_text, flags=re.IGNORECASE):
        return "Numeric Hospital / Corporate PO", template_hits["Numeric Hospital / Corporate PO"], 85

    hospital_strong = re.search(
        r"\bpurchase\s+order\b|\bsupply\s+order\b|\bhospital\s+order\b|\border\s+copy\b|"
        r"\bwork\s+order\b|\brate\s+contract\s+order\b|\bPGI\s*[/_\\-]\s*HRF|"
        r"\bHRF\s*[/_\\-]\s*GPO|\bGPO\s*:",
        combined_text,
        flags=re.IGNORECASE,
    )
    if template_scores["Hospital Order / HRF / GPO"] >= 2 and hospital_strong:
        return "Hospital Order / HRF / GPO", template_hits["Hospital Order / HRF / GPO"], 90

    has_dn_associates_name = re.search(r"\bdn\s*associates\b|\bdnassociates\b", combined_text, flags=re.IGNORECASE) is not None
    has_dn_invoice_number = bool(find_dn_invoice_candidates(combined_text))
    if (has_dn_associates_name and template_scores["DN Associates Invoice / DN POD"] >= 2) or has_dn_invoice_number:
        return "DN Associates Invoice / DN POD", template_hits["DN Associates Invoice / DN POD"], 90

    if template_scores["Generic Supplier Invoice"] >= 4:
        return "Generic Supplier Invoice", template_hits["Generic Supplier Invoice"], 80

    return "Unknown", "", 0


def detect_invoice_indicator(text: str) -> tuple[bool, str]:
    """Detect invoice structure from the full OCR text."""
    lowered_text = text.lower()
    invoice_keywords = [
        "tax invoice",
        "invoice no",
        "inv no",
        "gstin",
        "hsn/sac",
        "hsn\\sac",
        "cgst",
        "sgst",
        "igst",
        "taxable",
        "total amount",
        "bill to",
        "ship to",
        "original for buyer",
        "original for recipient",
        "invoice sr.no",
    ]
    found = [keyword for keyword in invoice_keywords if keyword in lowered_text]
    return bool(found), "; ".join(found)


def detect_supplier_invoice_origin(text: str, file_name: str) -> tuple[bool, str]:
    """Detect supplier/manufacturer/CFA/distributor invoices issued to DN Associates."""
    combined_text = f"{text}\n{file_name}\n{filename_search_text(file_name)}"
    found = []

    for pattern in SUPPLIER_ORIGIN_PATTERNS:
        match = re.search(pattern, combined_text, flags=re.IGNORECASE | re.DOTALL)
        if match:
            found.append(match.group(0).strip())

    if re.search(r"\b(?:SD|SI)\d{8,14}\b", combined_text, flags=re.IGNORECASE):
        found.append("Supplier invoice number SD/SI")

    issued_to_dn_patterns = [
        r"\bbill\s+to\s*:?.{0,80}\bd\s*n\s+associates\b",
        r"\bship\s+to\s*:?.{0,80}\bd\s*n\s+associates\b",
        r"\bcustomer\s+name\s*:?.{0,80}\bd\s*n\s+associates\b",
        r"\brecipient\s*/?\s*billed\s+to\s*:?.{0,80}\bd\s*n\s+associates\b",
        r"\bconsignee\s*/?\s*shipped\s+to\s*:?.{0,80}\bd\s*n\s+associates\b",
        r"\bbilled\s+to\s*:?.{0,80}\bd\s*n\s+associates\b",
        r"\bshipped\s+to\s*:?.{0,80}\bd\s*n\s+associates\b",
    ]
    issued_to_dn = any(re.search(pattern, combined_text, flags=re.IGNORECASE | re.DOTALL) for pattern in issued_to_dn_patterns)
    invoice_found, invoice_indicator = detect_invoice_indicator(combined_text)

    if issued_to_dn and invoice_found and not find_dn_invoice_candidates(combined_text):
        found.append(f"Issued to DN Associates: {invoice_indicator}")

    return bool(found), "; ".join(dict.fromkeys(found))


def is_dn_invoice_number(invoice_no: str) -> bool:
    """Return True when the extracted invoice number starts with DN."""
    invoice_no = (invoice_no or "").strip()
    return re.match(r"^DN(?:[\s:/\\_-]|\d)", invoice_no, flags=re.IGNORECASE) is not None


def detect_dn_own_invoice_origin(text: str, file_name: str, invoice_no: str) -> tuple[bool, str]:
    """Detect DN Associates' own sales invoice format."""
    combined_text = f"{text}\n{file_name}\n{filename_search_text(file_name)}"
    found = []

    if re.search(r"\bdn\s*associates\b|\bdnassociates\b|\bdn\s+associates\s+india\s+pvt\s+ltd\b", combined_text, flags=re.IGNORECASE):
        found.append("DN Associates name")

    if re.search(r"\be\s*[- ]?\s*4\s+phase\s+ii\s+transport\s+nagar\b", combined_text, flags=re.IGNORECASE):
        found.append("E-4 Phase II Transport Nagar")

    if is_dn_invoice_number(invoice_no) or find_dn_invoice_candidates(combined_text):
        found.append("DN-style invoice number")

    return bool(found), "; ".join(dict.fromkeys(found))


def is_invoice_like_text(text: str) -> bool:
    """Detect invoice structure anywhere on the OCR text."""
    lowered_text = text.lower()
    invoice_signals = [
        "tax invoice",
        "gst invoice",
        "invoice no",
        "invoice number",
        "inv no",
        "gstin",
        "cgst",
        "sgst",
        "taxable",
        "irn no",
        "ack no",
    ]
    return any(signal in lowered_text for signal in invoice_signals)


def has_receiving_confirmation(text: str) -> bool:
    """Detect customer receiving confirmation, stamp, signature, or acknowledgement."""
    lowered_text = text.lower()

    if any(indicator in lowered_text for indicator in POD_RECEIVING_INDICATORS):
        return True

    receiving_patterns = [
        r"\breceiv(?:ed|ing)\b.{0,40}\b(?:goods|material|item|stock|qty|quantity|signature|sign|stamp|seal)\b",
        r"\b(?:goods|material|item|stock|qty|quantity)\b.{0,40}\breceiv(?:ed|ing)\b",
        r"\b(?:drug|drugs|medicine|medicines|product|products)\b.{0,80}\b(?:good\s+condition|receiv(?:ed|ing))\b",
        r"\bhas\s+been\s+receiv(?:ed|ing)\b",
        r"\b(?:signed|signature|stamp|seal)\b.{0,40}\b(?:customer|hospital|receiver|recipient)\b",
        r"\b(?:customer|hospital|receiver|recipient)\b.{0,40}\b(?:signed|signature|stamp|seal)\b",
    ]
    return any(re.search(pattern, lowered_text, flags=re.IGNORECASE | re.DOTALL) for pattern in receiving_patterns)


def detect_pod_indicator(text: str, invoice_no: str, file_name: str) -> tuple[bool, str]:
    """Detect POD only when DN own invoice origin and receiving proof are both present."""
    dn_origin_found, dn_origin_indicator = detect_dn_own_invoice_origin(text, file_name, invoice_no)
    if dn_origin_found and has_receiving_confirmation(text):
        return True, f"{dn_origin_indicator}; receiving proof"

    return False, ""


def classify_document(text: str, file_name: str, invoice_no: str) -> dict:
    """
    Classify by origin first, then keywords.

    Version 1.0 priority:
    1. Hospital / CGHS / HRF / GPO / order origin -> Purchase Order
    2. Supplier/manufacturer/CFA/distributor invoice to DN -> Purchase Invoice
    3. DN Associates own sale invoice + receiving proof -> POD
    4. DN Associates own sale invoice without proof -> Review Required
    5. Generic invoice -> Purchase Invoice
    6. Unknown -> Review Required
    """
    template_name, template_indicator, template_score = detect_template(text, file_name)
    po_found, po_indicator = detect_po_indicators(text, file_name)
    invoice_found, invoice_indicator = detect_invoice_indicator(text)
    pod_found, pod_indicator = detect_pod_indicator(text, invoice_no, file_name)
    supplier_found, supplier_indicator = detect_supplier_invoice_origin(text, file_name)
    dn_origin_found, dn_origin_indicator = detect_dn_own_invoice_origin(text, file_name, invoice_no)
    receiving_found = has_receiving_confirmation(text)
    remarks = []

    base_result = {
        "template": template_name,
        "template_indicator": template_indicator,
    }

    if template_name in {
        "CGHS / AD Office Supplier Issue Desk",
        "Hospital Order / HRF / GPO",
        "Numeric Hospital / Corporate PO",
    } or po_found:
        if receiving_found:
            remarks.append("Hospital order detected; stamp/signature/received/verified text ignored")
        if invoice_found:
            remarks.append("Classification conflict: hospital/order indicators + invoice indicators; Purchase Order selected")
        return {
            **base_result,
            "document_type": "Purchase Order",
            "type_score": 55,
            "rule": f"Hospital/order origin priority: {template_indicator or po_indicator}",
            "po_indicator": template_indicator or po_indicator,
            "pod_indicator": pod_indicator,
            "invoice_indicator": invoice_indicator,
            "remarks": remarks,
        }

    if supplier_found or template_name in {"Sun Pharma Distributor Invoice", "Alembic Supplier Invoice"}:
        if receiving_found:
            remarks.append("Supplier invoice issued to DN; POD indicators ignored")
        return {
            **base_result,
            "document_type": "Purchase Invoice",
            "type_score": 55,
            "rule": f"Supplier/manufacturer invoice origin: {supplier_indicator or template_name}",
            "po_indicator": po_indicator,
            "pod_indicator": pod_indicator,
            "invoice_indicator": supplier_indicator or template_indicator or invoice_indicator,
            "remarks": remarks,
        }

    if dn_origin_found and receiving_found:
        return {
            **base_result,
            "document_type": "POD",
            "type_score": 55,
            "rule": f"DN Associates own invoice + receiving proof: {pod_indicator or dn_origin_indicator}",
            "po_indicator": po_indicator,
            "pod_indicator": pod_indicator or "Receiving proof",
            "invoice_indicator": invoice_indicator or template_indicator,
            "remarks": remarks,
        }

    if dn_origin_found:
        remarks.append("DN invoice found but receiving proof not confirmed")
        return {
            **base_result,
            "document_type": "Possible POD / DN Invoice",
            "type_score": 45,
            "rule": f"DN Associates own invoice found without receiving proof: {dn_origin_indicator}",
            "po_indicator": "",
            "pod_indicator": "Receiving proof not confirmed",
            "invoice_indicator": invoice_indicator,
            "remarks": remarks,
        }

    if template_name == "Generic Supplier Invoice" or invoice_found:
        if receiving_found:
            remarks.append("Only receiving text found, no DN invoice format; Purchase Invoice selected by generic invoice rule")
        return {
            **base_result,
            "document_type": "Purchase Invoice",
            "type_score": 45,
            "rule": f"Generic invoice rule: {template_indicator or invoice_indicator}",
            "po_indicator": "",
            "pod_indicator": "",
            "invoice_indicator": template_indicator or invoice_indicator,
            "remarks": remarks,
        }

    if receiving_found:
        remarks.append("Only receiving text found, no DN invoice format")

    return {
        **base_result,
        "document_type": "Unknown",
        "type_score": 0,
        "rule": "No strong PO, POD, or invoice indicator found",
        "po_indicator": "",
        "pod_indicator": "",
        "invoice_indicator": "",
        "remarks": remarks,
    }


def identify_document_type(text: str, file_name: str = "", invoice_no: str = "") -> tuple[str, int, str]:
    """Compatibility wrapper used by quick tests and older code paths."""
    if not invoice_no:
        invoice_no, _, _ = choose_invoice_number(text, file_name)
    classification = classify_document(text, file_name, invoice_no)
    return classification["document_type"], classification["type_score"], classification["rule"]


def first_regex_match(patterns: list[str], text: str) -> str:
    """Return the first useful value found by a list of regex patterns."""
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            value = match.group(1).strip()
            value = re.sub(r"\s+", " ", value)
            value = value.strip(":-#., ")

            if value and value.lower() not in {"order", "no", "number", "date", "invoice", "po", "p.o", "challan"}:
                return value

    return ""


def extract_invoice_number(text: str) -> str:
    """Extract likely invoice number using common invoice labels."""
    invoice_no, _, _ = choose_invoice_number(text, "")
    return invoice_no


def extract_po_number(text: str) -> str:
    """Extract likely purchase order number using PO labels."""
    patterns = [
        r"\bpgi\s*[/_\\-]\s*hrf\s*[/_\\-]\s*med\s*[-/_\\]?\s*\d{2,6}\s*[/_\\-]\s*\d{4}\s*[-/_\\]\s*\d{2}\s*[/_\\-]\s*\d{3,8}\b",
        r"\bkgmc\s*[/_\\-]\s*hrf\s*[/_\\-]\s*\d{2,6}\b",
        r"\bhrf\s*[/_\\-]\s*gpo\s*[:/_\\-]\s*\d{4}\s*[/_\\-]\s*\d{3,8}\b",
        r"\bgpo\s*[:/_\\-]\s*\d{4}\s*[/_\\-]\s*\d{3,8}\b",
        r"\border\s*(?:no\.?|number)?\s*[:\-#,]?\s*(242604\d{3,8})\b",
        r"\b242604\d{3,8}\b",
        r"\bd?262000\d{6,}\b",
        r"\b261000\d{6,}\b",
        r"\border\s*number\s+order\s*no\.?,?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bpurchase\s*order\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bsupply\s*order\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bhospital\s*order\s*(?:no\.?|number\.?|#)?\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bwork\s*order\s*(?:no\.?|number\.?|#)?\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\b(?:po|p\.o\.)\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bpurchase\s*order\s*[:\-#]\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\border\s*(?:no\.?|number\.?|ne)\s*[:\-#,]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
    ]
    for pattern in patterns:
        match = re.search(pattern, text or "", flags=re.IGNORECASE)
        if match:
            value = match.group(1) if match.groups() else match.group(0)
            value = canonical_order_number(value)
            if value and not is_suspicious_number(value):
                return value

    return ""


def extract_order_number(text: str) -> str:
    """Extract likely order/delivery number from PDCN, order, or delivery labels."""
    patterns = [
        r"\border\s*number\s+order\s*no\.?,?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\border\s*(?:no\.?|number\.?|#)\s*[:\-#,]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\border\s*[:\-#]\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bdelivery\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bchallan\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\b(?:pdcn|dc)\s*(?:no\.?|number\.?|#)?\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bdn\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
    ]
    order_no = first_regex_match(patterns, text)
    return canonical_order_number(order_no)


def canonical_order_number(value: str) -> str:
    """Normalize order numbers from OCR/file names while preserving meaning."""
    value = normalize_extracted_number(value)
    if not value:
        return ""

    value = re.sub(r"(?i)^orderno", "", value)
    value = re.sub(r"(?i)^purchaseorder", "", value)
    value = value.strip(":-#.,_ ")

    upper_value = value.upper()
    upper_value = re.sub(r"KGMC[/_\\-]HRF[/_\\-]", "KGMC/HRF/", upper_value)
    upper_value = re.sub(r"PGI[/_\\-]HRF[/_\\-]MED[/_\\-]?", "PGI/HRF/Med-", upper_value, flags=re.IGNORECASE)
    upper_value = re.sub(r"HRF[/_\\-]GPO[:/_\\-]", "HRF/GPO:", upper_value)
    upper_value = re.sub(r"GPO[:/_\\-]", "GPO:", upper_value)
    return upper_value


def choose_order_number(ocr_text: str, file_name: str) -> tuple[str, str]:
    """Prefer file-name order numbers when OCR is missing or noisy."""
    file_text = filename_search_text(file_name)
    file_order = extract_po_number(file_text) or extract_order_number(file_text)
    ocr_order = extract_po_number(ocr_text) or extract_order_number(ocr_text)

    if file_order and ocr_order:
        if file_order == ocr_order:
            return ocr_order, "OCR+FileName"
        return file_order, "FileName"

    if file_order:
        return file_order, "FileName"

    if ocr_order:
        return ocr_order, "OCR"

    return "", ""


def extract_date(text: str) -> str:
    """Extract and normalize a likely document date."""
    date_patterns = [
        r"\b(\d{1,2}/\d{1,2}/\d{2,4})\b",
        r"\b(\d{1,2}-\d{1,2}-\d{2,4})\b",
        r"\b(\d{1,2}\.\d{1,2}\.\d{2,4})\b",
        r"\b(\d{4}/\d{1,2}/\d{1,2})\b",
        r"\b(\d{4}-\d{1,2}-\d{1,2})\b",
        r"\b(\d{4}\.\d{1,2}\.\d{1,2})\b",
        r"\b(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{2,4})\b",
    ]

    raw_date = first_regex_match(date_patterns, text)
    if not raw_date:
        return ""

    known_formats = [
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%d.%m.%Y",
        "%d/%m/%y",
        "%d-%m-%y",
        "%d.%m.%y",
        "%Y/%m/%d",
        "%Y-%m-%d",
        "%Y.%m.%d",
        "%d %b %Y",
        "%d %B %Y",
        "%d %b %y",
        "%d %B %y",
    ]

    for date_format in known_formats:
        try:
            parsed = datetime.strptime(raw_date, date_format)
            return parsed.strftime("%Y-%m-%d")
        except ValueError:
            continue

    return raw_date


def extract_customer_name(text: str) -> str:
    """
    Extract a likely customer or hospital name.

    OCR varies a lot by document design, so this intentionally uses simple
    labels first and then falls back to a line containing 'hospital'.
    """
    for customer_name, pattern in KNOWN_CUSTOMER_PATTERNS:
        if re.search(pattern, text or "", flags=re.IGNORECASE | re.DOTALL):
            return customer_name

    patterns = [
        r"\b(?:customer\s*name|hospital\s*name|bill\s*to|ship\s*to|consignee|customer|hospital)\s*[:\-]?\s*([A-Za-z0-9 &.,()\/\-]{3,80})",
    ]
    customer = first_regex_match(patterns, text)

    if customer:
        return clean_customer_name(customer)

    for line in text.splitlines():
        clean_line = line.strip()
        if "hospital" in clean_line.lower() and len(clean_line) <= 80:
            return clean_customer_name(clean_line)

    return ""


def clean_customer_name(customer: str) -> str:
    """Remove extra words and punctuation from the extracted customer value."""
    customer = re.sub(r"\s+", " ", customer).strip()
    customer = re.sub(r"\b(?:i\.ac\.in|bac|inv|tied|ont|final\s+issue|supplier|action|delivery\s+location)\b", " ", customer, flags=re.IGNORECASE)
    customer = re.sub(r"\S+@\S+", " ", customer)
    customer = re.sub(r"[^A-Za-z0-9 &.,()\/\-]", " ", customer)
    customer = re.sub(r"\s+", " ", customer).strip()
    customer = re.split(r"\b(?:date|invoice|po|order|gstin|phone|mobile)\b", customer, flags=re.IGNORECASE)[0]
    customer = customer.strip(":-#., ")
    return customer if len(customer) >= 3 else ""


def choose_primary_number(document_type: str, order_no: str, invoice_no: str, po_no: str) -> str:
    """Pick the best number for the renamed file based on document type."""
    if document_type == "POD":
        return invoice_no

    if document_type == "Purchase Invoice":
        return invoice_no

    if document_type == "Purchase Order":
        return po_no or order_no

    return invoice_no or po_no or order_no


def calculate_confidence(
    document_type: str,
    type_score: int,
    primary_number: str,
    extracted_date: str,
    customer: str,
    template_name: str = "Unknown",
    number_source: str = "",
    ocr_quality: int = 0,
    has_conflict: bool = False,
) -> int:
    """Calculate conservative V3 confidence from template, number, OCR, and conflict."""
    if document_type == "Unknown":
        return 0

    confidence = type_score

    if template_name and template_name != "Unknown":
        confidence += 30
    else:
        confidence += 15

    if primary_number:
        confidence += 25

    if number_source == "OCR+FileName":
        confidence += 15
    elif number_source in {"OCR", "FileName", "Manual"}:
        confidence += 10

    if ocr_quality >= 180:
        confidence += 5
    elif ocr_quality < 40:
        confidence -= 15

    if has_conflict:
        confidence -= 15

    return max(0, min(confidence, 100))


# ---------------------------------------------------------------------------
# File naming and movement
# ---------------------------------------------------------------------------

def safe_filename_part(value: str, fallback: str) -> str:
    """Make extracted text safe for use in a Windows file name."""
    if not value:
        value = fallback

    value = re.sub(r"[<>:\"/\\|?*]", "_", value)
    value = re.sub(r"[\s\-]+", "_", value)
    value = re.sub(r"\s+", "_", value)
    value = re.sub(r"_+", "_", value)
    return value.strip("_.")[:60] or fallback


def document_type_code(document_type: str) -> str:
    """Return the short document type code used in final filenames."""
    return {
        "POD": "POD",
        "Purchase Invoice": "PI",
        "Purchase Order": "PO",
    }.get(document_type, "ReviewRequired")


def build_new_filename(
    document_type: str,
    invoice_no: str,
    order_no: str,
    po_no: str,
    customer: str,
    extension: str,
) -> str:
    """Create the final file name as DocumentType_DocumentNumber."""
    type_part = document_type_code(document_type)

    if document_type == "POD":
        number_part = safe_filename_part(invoice_no, "NoInvoice")
        return f"{type_part}_{number_part}{extension.lower()}"

    if document_type == "Purchase Invoice":
        number_part = safe_filename_part(invoice_no, "NoInvoice")
        return f"{type_part}_{number_part}{extension.lower()}"

    if document_type == "Purchase Order":
        number_part = safe_filename_part(po_no or order_no, "NoOrder")
        return f"{type_part}_{number_part}{extension.lower()}"

    number_part = safe_filename_part(invoice_no or po_no or order_no, "NoNumber")
    return f"{type_part}_{number_part}{extension.lower()}"


def unique_destination_path(folder: Path, filename: str) -> Path:
    """Avoid overwriting files when two documents produce the same name."""
    destination = folder / filename

    if not destination.exists():
        return destination

    stem = destination.stem
    suffix = destination.suffix
    counter = 2

    while True:
        candidate = folder / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def backup_original(file_path: Path) -> Path:
    """Copy the original file into the backup folder before moving it."""
    backup_path = unique_destination_path(BACKUP_DIR, file_path.name)
    shutil.copy2(file_path, backup_path)
    return backup_path


def cache_key_for_file(file_path: Path, settings: dict) -> str:
    """Create a cache key from file identity and processing settings."""
    stat = file_path.stat()
    payload = {
        "file_name": file_path.name,
        "size": stat.st_size,
        "mtime": stat.st_mtime,
        "settings": normalize_processing_settings(settings),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def load_cached_analysis(file_path: Path, settings: dict):
    """Load cached OCR/classification result if available."""
    cache_path = CACHE_DIR / f"{cache_key_for_file(file_path, settings)}.json"
    if not cache_path.exists():
        return None

    try:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_cached_analysis(file_path: Path, settings: dict, result: dict, ocr_text: str) -> None:
    """Save OCR text and analysis for repeated review without rerunning OCR."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE_DIR / f"{cache_key_for_file(file_path, settings)}.json"
    payload = {"result": result, "ocr_text": ocr_text}
    cache_path.write_text(json.dumps(payload, ensure_ascii=True, indent=2), encoding="utf-8")


def build_analysis_result(
    file_path: Path,
    extracted_text: str,
    ocr_meta: dict,
    settings: dict,
    processing_time: float,
    early_stop_used: bool,
    cache_used: bool,
    include_ocr_text: bool = False,
) -> dict:
    """Build one mapping row from OCR text plus filename/template rules."""
    remarks = []
    combined_text = f"{filename_search_text(file_path.name)}\n{extracted_text}"
    orientation_used = ocr_meta.get("orientation", "")
    ocr_quality = int(ocr_meta.get("quality", 0) or 0)
    ocr_calls = int(ocr_meta.get("calls", 0) or 0)
    ocr_mode = ocr_meta.get("mode", "")

    invoice_no, invoice_source, invoice_remark = choose_invoice_number(combined_text, file_path.name)
    if invoice_remark:
        remarks.append(invoice_remark)

    classification = classify_document(combined_text, file_path.name, invoice_no)
    document_type = classification["document_type"]
    type_score = classification["type_score"]
    remarks.extend(classification["remarks"])

    order_no, order_source = choose_order_number(combined_text, file_path.name)
    po_no = order_no
    extracted_date = extract_date(combined_text)
    customer = extract_customer_name(combined_text) or "UnknownCustomer"
    primary_number = choose_primary_number(document_type, order_no, invoice_no, po_no)
    number_source = order_source if document_type == "Purchase Order" else invoice_source
    has_conflict = any("Classification conflict" in remark for remark in remarks)
    confidence = calculate_confidence(
        document_type,
        type_score,
        primary_number,
        extracted_date,
        customer,
        classification["template"],
        number_source,
        ocr_quality,
        has_conflict,
    )

    if not primary_number:
        remarks.append("No primary number found")
    if primary_number and is_suspicious_number(primary_number):
        remarks.append(f"Suspicious primary number: {primary_number}")
        confidence = min(confidence, 40)
    if document_type == "POD" and "receiving confirmation" in classification["pod_indicator"].lower() and not invoice_no:
        remarks.append("Weak POD evidence: receiving confirmation found but DN invoice number is missing")
        confidence = min(confidence, 40)
    if ocr_quality < 40 and ocr_mode != "filename":
        remarks.append("OCR quality is low")
    if confidence < REVIEW_CONFIDENCE_LIMIT:
        remarks.append(f"Confidence below {REVIEW_CONFIDENCE_LIMIT}")

    new_filename = ""
    status = "Review Required"

    processable_types = {"POD", "Purchase Invoice", "Purchase Order"}
    if document_type in processable_types and primary_number and not is_suspicious_number(primary_number) and confidence >= REVIEW_CONFIDENCE_LIMIT:
        new_filename = build_new_filename(
            document_type,
            invoice_no,
            order_no,
            po_no,
            customer,
            file_path.suffix,
        )
        status = "Processed"

    result = {
        "Original File Name": file_path.name,
        "New File Name": new_filename,
        "Document Type": document_type,
        "Template Detected": classification["template"],
        "Extracted Invoice No": invoice_no,
        "Extracted Order No": order_no,
        "Extracted PO No": po_no,
        "Extracted Date": extracted_date,
        "Customer/Hospital": customer,
        "Primary Number Used": primary_number,
        "Number Source": number_source,
        "Classification Rule Used": classification["rule"],
        "PO Indicator Found": classification["po_indicator"],
        "POD Indicator Found": classification["pod_indicator"],
        "Invoice Indicator Found": classification["invoice_indicator"],
        "Orientation Used": orientation_used,
        "OCR Quality Score": ocr_quality,
        "Processing Mode": settings["processing_mode"],
        "OCR Mode Used": ocr_mode,
        "OCR Calls Count": ocr_calls,
        "Processing Time Seconds": round(processing_time, 2),
        "Early Stop Used": "Yes" if early_stop_used else "No",
        "Cache Used": "Yes" if cache_used else "No",
        "Confidence": confidence,
        "Status": status,
        "Remarks": "; ".join(remarks),
        "Batch ID": "",
    }
    if include_ocr_text:
        result["OCR Text"] = extracted_text
    return result


def should_stop_early(result: dict) -> bool:
    """Stop when template/number confidence is high and there is no conflict."""
    if result["Status"] != "Processed":
        return False

    if result["Confidence"] < 85:
        return False

    if "Classification conflict" in result.get("Remarks", ""):
        return False

    return bool(result.get("Primary Number Used"))


def should_run_deep_ocr(result: dict, settings: dict) -> bool:
    """Escalate only for unclear files, unless user selected Fast Mode."""
    if settings["processing_mode"] == "Fast Mode":
        return False

    if settings["processing_mode"] == "Deep Mode":
        return True

    if result["Status"] == "Review Required":
        return True

    if result["Confidence"] < 85:
        return True

    if int(result.get("OCR Quality Score", 0) or 0) < 70:
        return True

    if "Classification conflict" in result.get("Remarks", ""):
        return True

    return False


def filename_only_candidate(file_path: Path, settings: dict, start_time: float) -> dict:
    """Stage 0: classify from strong filename patterns before OCR."""
    filename_text = filename_search_text(file_path.name)
    meta = {"orientation": "filename", "quality": ocr_quality_score(filename_text, file_path.name), "calls": 0, "mode": "filename"}
    return build_analysis_result(file_path, filename_text, meta, settings, time.time() - start_time, True, False)


def filename_candidate_can_skip_ocr(result: dict, settings: dict) -> bool:
    """Only skip OCR for very strong filename-only cases."""
    if settings["processing_mode"] == "Deep Mode":
        return False

    if not should_stop_early(result):
        return False

    template = result.get("Template Detected", "")
    if template in {"Sun Pharma Distributor Invoice", "Alembic Supplier Invoice", "Numeric Hospital / Corporate PO"}:
        return True

    if result["Document Type"] == "Purchase Order" and result["Number Source"] in {"FileName", "OCR+FileName"}:
        return True

    return False


def analyze_document(file_path: Path, include_ocr_text: bool = False, settings=None, force_ocr: bool = False) -> dict:
    """Run staged OCR/classification and stop once confidence is sufficient."""
    settings = normalize_processing_settings(settings)
    start_time = time.time()

    if not force_ocr:
        cached = load_cached_analysis(file_path, settings)
        if cached:
            result = cached["result"]
            result["Cache Used"] = "Yes"
            if include_ocr_text:
                result["OCR Text"] = cached.get("ocr_text", "")
            return result

    try:
        filename_result = filename_only_candidate(file_path, settings, start_time)
        if filename_candidate_can_skip_ocr(filename_result, settings):
            save_cached_analysis(file_path, settings, filename_result, "")
            if include_ocr_text:
                filename_result["OCR Text"] = ""
            return filename_result

        fast_ocr = extract_text_with_metadata(file_path, settings=settings, deep=False)
        fast_result = build_analysis_result(
            file_path,
            fast_ocr["text"],
            fast_ocr,
            settings,
            time.time() - start_time,
            should_stop_early(filename_result),
            False,
            include_ocr_text,
        )

        if should_stop_early(fast_result) and not should_run_deep_ocr(fast_result, settings):
            fast_result["Early Stop Used"] = "Yes"
            save_cached_analysis(file_path, settings, fast_result, fast_ocr["text"])
            return fast_result

        if should_run_deep_ocr(fast_result, settings):
            deep_ocr = extract_text_with_metadata(file_path, settings=settings, deep=True)
            combined_text = f"{fast_ocr['text']}\n{deep_ocr['text']}"
            deep_meta = {
                "orientation": deep_ocr["orientation"],
                "quality": max(fast_ocr["quality"], deep_ocr["quality"]),
                "calls": fast_ocr["calls"] + deep_ocr["calls"],
                "mode": f"{fast_ocr['mode']}+{deep_ocr['mode']}",
            }
            deep_result = build_analysis_result(
                file_path,
                combined_text,
                deep_meta,
                settings,
                time.time() - start_time,
                False,
                False,
                include_ocr_text,
            )
            save_cached_analysis(file_path, settings, deep_result, combined_text)
            return deep_result

        save_cached_analysis(file_path, settings, fast_result, fast_ocr["text"])
        return fast_result

    except Exception as error:
        result = {
            "Original File Name": file_path.name,
            "New File Name": "",
            "Document Type": "Unknown",
            "Template Detected": "Unknown",
            "Extracted Invoice No": "",
            "Extracted Order No": "",
            "Extracted PO No": "",
            "Extracted Date": "",
            "Customer/Hospital": "",
            "Primary Number Used": "",
            "Number Source": "",
            "Classification Rule Used": "OCR failed",
            "PO Indicator Found": "",
            "POD Indicator Found": "",
            "Invoice Indicator Found": "",
            "Orientation Used": "",
            "OCR Quality Score": 0,
            "Processing Mode": settings["processing_mode"],
            "OCR Mode Used": "",
            "OCR Calls Count": 0,
            "Processing Time Seconds": round(time.time() - start_time, 2),
            "Early Stop Used": "No",
            "Cache Used": "No",
            "Confidence": 0,
            "Status": "Review Required",
            "Remarks": f"OCR failed: {error}",
            "Batch ID": "",
        }
        if include_ocr_text:
            result["OCR Text"] = ""
        return result


def process_file(file_path: Path, settings=None, batch_id: str = "") -> dict:
    """Back up a file, analyze it, then move it to auto-labelled or review."""
    result = analyze_document(file_path, settings=settings)
    result["Batch ID"] = batch_id

    try:
        backup_original(file_path)
        auto_labelled_folder = batch_auto_labelled_dir(batch_id) if batch_id else AUTO_LABELLED_DIR
        review_folder = batch_review_dir(batch_id) if batch_id else REVIEW_DIR
        auto_labelled_folder.mkdir(parents=True, exist_ok=True)
        review_folder.mkdir(parents=True, exist_ok=True)

        if result["Status"] == "Processed":
            destination = unique_destination_path(auto_labelled_folder, result["New File Name"])
            shutil.move(str(file_path), destination)
            result["New File Name"] = destination.name
            result["Status"] = "Auto Labelled"
        else:
            destination = unique_destination_path(review_folder, file_path.name)
            shutil.move(str(file_path), destination)

    except Exception as error:
        result["Status"] = "Review Required"
        result["Remarks"] = f"{result['Remarks']}; File movement failed: {error}".strip("; ")

    return result


def build_manual_result(
    file_path: Path,
    document_type: str,
    document_number: str,
) -> dict:
    """Create a mapping row from user-corrected review values."""
    document_number = normalize_extracted_number(document_number)
    invoice_no = document_number if document_type in {"POD", "Purchase Invoice"} else ""
    order_no = document_number if document_type == "Purchase Order" else ""
    po_no = order_no if document_type == "Purchase Order" else ""
    customer = ""
    extracted_date = ""
    primary_number = choose_primary_number(document_type, order_no, invoice_no, po_no)
    new_filename = ""
    status = "Review Required"
    remarks = []

    if primary_number:
        new_filename = build_new_filename(
            document_type,
            invoice_no,
            order_no,
            po_no,
            customer,
            file_path.suffix,
        )
        status = "Manually Processed"
    else:
        remarks.append("Manual correction missing required primary number")

    return {
        "Original File Name": file_path.name,
        "New File Name": new_filename,
        "Document Type": document_type,
        "Template Detected": "Manual",
        "Extracted Invoice No": invoice_no,
        "Extracted Order No": order_no,
        "Extracted PO No": po_no,
        "Extracted Date": extracted_date,
        "Customer/Hospital": customer,
        "Primary Number Used": primary_number,
        "Number Source": "Manual",
        "Classification Rule Used": "Manual review correction",
        "PO Indicator Found": "",
        "POD Indicator Found": "",
        "Invoice Indicator Found": "",
        "Orientation Used": "",
        "OCR Quality Score": "",
        "Processing Mode": "Manual",
        "OCR Mode Used": "",
        "OCR Calls Count": 0,
        "Processing Time Seconds": 0,
        "Early Stop Used": "",
        "Cache Used": "",
        "Confidence": 100 if primary_number else 0,
        "Status": status,
        "Remarks": "; ".join(remarks),
        "Batch ID": "",
    }


def apply_manual_review_correction(
    file_path: Path,
    document_type: str,
    document_number: str,
    batch_id: str = "",
) -> tuple[dict, Path]:
    """Rename a review file using manually corrected values and move it to auto-labelled."""
    result = build_manual_result(file_path, document_type, document_number)
    result["Batch ID"] = batch_id

    if result["Status"] != "Manually Processed":
        return result, Path("")

    processed_folder = batch_auto_labelled_dir(batch_id) if batch_id else AUTO_LABELLED_DIR
    processed_folder.mkdir(parents=True, exist_ok=True)
    destination = unique_destination_path(processed_folder, result["New File Name"])
    shutil.move(str(file_path), destination)
    result["New File Name"] = destination.name
    output_path = save_mapping_excel([result], batch_id=batch_id)
    return result, output_path


def approve_current_filename(file_path: Path, batch_id: str, source_label: str, analysis: Optional[dict] = None, remarks: str = "") -> tuple[dict, Path]:
    """Approve a file without changing its current file name."""
    analysis = analysis or {}
    final_folder = batch_final_approved_dir(batch_id) if batch_id else FINAL_APPROVED_DIR
    final_folder.mkdir(parents=True, exist_ok=True)
    destination = unique_destination_path(final_folder, file_path.name)
    shutil.move(str(file_path), destination)
    result = {
        "Original File Name": analysis.get("Original File Name", file_path.name),
        "New File Name": destination.name,
        "Document Type": analysis.get("Document Type", ""),
        "Template Detected": analysis.get("Template Detected", "Verification"),
        "Extracted Invoice No": analysis.get("Extracted Invoice No", ""),
        "Extracted Order No": analysis.get("Extracted Order No", ""),
        "Extracted PO No": analysis.get("Extracted PO No", ""),
        "Extracted Date": analysis.get("Extracted Date", ""),
        "Customer/Hospital": analysis.get("Customer/Hospital", ""),
        "Primary Number Used": analysis.get("Primary Number Used", ""),
        "Number Source": "Verified",
        "Classification Rule Used": f"Approved from {source_label}",
        "PO Indicator Found": analysis.get("PO Indicator Found", ""),
        "POD Indicator Found": analysis.get("POD Indicator Found", ""),
        "Invoice Indicator Found": analysis.get("Invoice Indicator Found", ""),
        "Orientation Used": analysis.get("Orientation Used", ""),
        "OCR Quality Score": analysis.get("OCR Quality Score", ""),
        "Processing Mode": "Verification",
        "OCR Mode Used": "",
        "OCR Calls Count": 0,
        "Processing Time Seconds": 0,
        "Early Stop Used": "",
        "Cache Used": "",
        "Confidence": 100,
        "Status": "Approved",
        "Remarks": remarks,
        "Batch ID": batch_id,
    }
    output_path = save_mapping_excel([result], batch_id=batch_id)
    return result, output_path


def edit_and_approve_file(
    file_path: Path,
    document_type: str,
    document_number: str,
    batch_id: str = "",
    source_label: str = "Manual Review",
) -> tuple[dict, Path]:
    """Rename a file with corrected values and move it to Final_Approved."""
    result = build_manual_result(file_path, document_type, document_number)
    result["Batch ID"] = batch_id

    if result["Status"] != "Manually Processed":
        return result, Path("")

    final_folder = batch_final_approved_dir(batch_id) if batch_id else FINAL_APPROVED_DIR
    final_folder.mkdir(parents=True, exist_ok=True)
    destination = unique_destination_path(final_folder, result["New File Name"])
    shutil.move(str(file_path), destination)
    result["New File Name"] = destination.name
    result["Status"] = "Edited & Approved"
    result["Classification Rule Used"] = f"Edit & approve verification from {source_label}"
    output_path = save_mapping_excel([result], batch_id=batch_id)
    return result, output_path


def send_auto_labelled_to_review(file_path: Path, batch_id: str) -> tuple[dict, Path]:
    """Move an auto-labelled file back to Review Required for later correction."""
    review_folder = batch_review_dir(batch_id) if batch_id else REVIEW_DIR
    review_folder.mkdir(parents=True, exist_ok=True)
    destination = unique_destination_path(review_folder, file_path.name)
    shutil.move(str(file_path), destination)
    result = {
        "Original File Name": file_path.name,
        "New File Name": "",
        "Document Type": "",
        "Template Detected": "Verification",
        "Extracted Invoice No": "",
        "Extracted Order No": "",
        "Extracted PO No": "",
        "Extracted Date": "",
        "Customer/Hospital": "",
        "Primary Number Used": "",
        "Number Source": "",
        "Classification Rule Used": "User sent auto-labelled file to review",
        "PO Indicator Found": "",
        "POD Indicator Found": "",
        "Invoice Indicator Found": "",
        "Orientation Used": "",
        "OCR Quality Score": "",
        "Processing Mode": "Verification",
        "OCR Mode Used": "",
        "OCR Calls Count": 0,
        "Processing Time Seconds": 0,
        "Early Stop Used": "",
        "Cache Used": "",
        "Confidence": "",
        "Status": "Sent to Review",
        "Remarks": "Auto-labelled file needs manual review",
        "Batch ID": batch_id,
    }
    output_path = save_mapping_excel([result], batch_id=batch_id)
    return result, output_path


def get_pdf_page_count(file_path: Path) -> int:
    """Return PDF page count for review navigation."""
    try:
        return int(pdfinfo_from_path(str(file_path)).get("Pages", 1))
    except Exception:
        return 1


def load_preview_image(file_path: Path, page_number: int = 1):
    """Load an image preview, or a selected PDF page, for the review screen."""
    try:
        if file_path.suffix.lower() == ".pdf":
            pages = convert_from_path(str(file_path), dpi=100, first_page=page_number, last_page=page_number)
            return pages[0] if pages else None

        return ImageOps.exif_transpose(Image.open(file_path))
    except Exception:
        return None


def render_document_preview(file_path: Path, key_prefix: str) -> None:
    """Render document preview with rotate, zoom, reset, and PDF page controls."""
    active_file_key = f"{key_prefix}_active_file"
    if st.session_state.get(active_file_key) != str(file_path):
        st.session_state[active_file_key] = str(file_path)
        st.session_state[f"{key_prefix}_rotation"] = 0
        st.session_state[f"{key_prefix}_zoom"] = 1.0
        st.session_state[f"{key_prefix}_page"] = 1

    rotation_key = f"{key_prefix}_rotation"
    zoom_key = f"{key_prefix}_zoom"
    page_key = f"{key_prefix}_page"
    page_count = get_pdf_page_count(file_path) if file_path.suffix.lower() == ".pdf" else 1
    st.session_state[page_key] = max(1, min(int(st.session_state.get(page_key, 1)), page_count))

    control_cols = st.columns(7)
    if control_cols[0].button("Rotate left", key=f"{key_prefix}_rotate_left"):
        st.session_state[rotation_key] = (int(st.session_state.get(rotation_key, 0)) + 90) % 360
    if control_cols[1].button("Rotate right", key=f"{key_prefix}_rotate_right"):
        st.session_state[rotation_key] = (int(st.session_state.get(rotation_key, 0)) - 90) % 360
    if control_cols[2].button("Zoom in", key=f"{key_prefix}_zoom_in"):
        st.session_state[zoom_key] = min(float(st.session_state.get(zoom_key, 1.0)) + 0.25, 3.0)
    if control_cols[3].button("Zoom out", key=f"{key_prefix}_zoom_out"):
        st.session_state[zoom_key] = max(float(st.session_state.get(zoom_key, 1.0)) - 0.25, 0.5)
    if control_cols[4].button("Reset view", key=f"{key_prefix}_reset_view"):
        st.session_state[rotation_key] = 0
        st.session_state[zoom_key] = 1.0
        st.session_state[page_key] = 1
    if control_cols[5].button("Previous page", key=f"{key_prefix}_previous_page", disabled=page_count <= 1 or st.session_state[page_key] <= 1):
        st.session_state[page_key] -= 1
    if control_cols[6].button("Next page", key=f"{key_prefix}_next_page", disabled=page_count <= 1 or st.session_state[page_key] >= page_count):
        st.session_state[page_key] += 1

    preview_image = load_preview_image(file_path, st.session_state[page_key])
    if preview_image is None:
        st.warning("Preview is not available for this file.")
        return

    rotation = int(st.session_state.get(rotation_key, 0))
    zoom = float(st.session_state.get(zoom_key, 1.0))
    if rotation:
        preview_image = preview_image.rotate(rotation, expand=True)
    if zoom != 1.0:
        width, height = preview_image.size
        preview_image = preview_image.resize((max(1, int(width * zoom)), max(1, int(height * zoom))))

    caption = file_path.name
    if page_count > 1:
        caption = f"{file_path.name} - page {st.session_state[page_key]} of {page_count}"
    st.image(preview_image, caption=caption, use_container_width=True)


def mapping_row_to_analysis(row: dict) -> dict:
    """Convert an Excel mapping row into the review-analysis shape."""
    return {column: "" if pd.isna(row.get(column, "")) else row.get(column, "") for column in OUTPUT_COLUMNS}


def find_mapping_analysis(batch_id: str, file_path: Path, source_label: str) -> dict:
    """Load previous analysis details for a batch file from the mapping Excel."""
    mapping_path = batch_mapping_path(batch_id)
    if not mapping_path.exists():
        return {}

    try:
        dataframe = pd.read_excel(mapping_path).fillna("")
    except Exception:
        return {}

    new_file_column = dataframe["New File Name"] if "New File Name" in dataframe.columns else pd.Series([""] * len(dataframe))
    original_file_column = dataframe["Original File Name"] if "Original File Name" in dataframe.columns else pd.Series([""] * len(dataframe))

    if source_label == "Auto Labelled":
        matches = dataframe[new_file_column == file_path.name]
    else:
        matches = dataframe[(original_file_column == file_path.name) | (new_file_column == file_path.name)]

    if matches.empty:
        return {}

    return mapping_row_to_analysis(matches.iloc[-1].to_dict())


def find_supported_files(input_dir: Path) -> list[Path]:
    """Return supported files from the selected input folder."""
    if not input_dir.exists() or not input_dir.is_dir():
        return []

    return sorted(
        file_path
        for file_path in input_dir.iterdir()
        if file_path.is_file() and file_path.suffix.lower() in SUPPORTED_EXTENSIONS
    )


def save_uploaded_files(uploaded_files) -> list[Path]:
    """Save browser-uploaded documents into the app input queue."""
    saved_files = []
    for uploaded_file in uploaded_files or []:
        original_name = Path(uploaded_file.name).name
        extension = Path(original_name).suffix.lower()
        if extension not in SUPPORTED_EXTENSIONS:
            continue

        destination = unique_destination_path(DEFAULT_INPUT_DIR, original_name)
        destination.write_bytes(uploaded_file.getbuffer())
        saved_files.append(destination)

    return saved_files


def make_zip_download(file_paths: list[Path]) -> bytes:
    """Create an in-memory ZIP file for browser download."""
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, "w", zipfile.ZIP_DEFLATED) as zip_file:
        for file_path in file_paths:
            if file_path.exists() and file_path.is_file():
                zip_file.write(file_path, arcname=file_path.name)

    zip_buffer.seek(0)
    return zip_buffer.getvalue()


def render_batch_downloads(batch_id: str) -> None:
    """Show persistent download buttons for the current/selected batch."""
    if not batch_id:
        st.info("Process a batch first to enable downloads.")
        return

    mapping_path = batch_mapping_path(batch_id)
    auto_labelled_files = find_supported_files(batch_auto_labelled_dir(batch_id))
    review_files = find_supported_files(batch_review_dir(batch_id))
    final_files = find_supported_files(batch_final_approved_dir(batch_id))

    st.caption(f"Downloads for {batch_id}")
    download_col1, download_col2, download_col3, download_col4 = st.columns(4)

    with download_col1:
        if mapping_path.exists():
            st.download_button(
                label="Download Excel Mapping",
                data=mapping_path.read_bytes(),
                file_name=mapping_path.name,
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key=f"download_excel_{batch_id}",
            )
        else:
            st.button("Download Excel Mapping", disabled=True, key=f"download_excel_disabled_{batch_id}")

    with download_col2:
        if auto_labelled_files:
            st.download_button(
                label=f"Download Auto Labelled ({len(auto_labelled_files)})",
                data=make_zip_download(auto_labelled_files),
                file_name=f"{batch_id}_auto_labelled_files.zip",
                mime="application/zip",
                key=f"download_auto_labelled_{batch_id}",
            )
        else:
            st.button("Download Auto Labelled (0)", disabled=True, key=f"download_auto_labelled_disabled_{batch_id}")

    with download_col3:
        if review_files:
            st.download_button(
                label=f"Download Review Files ({len(review_files)})",
                data=make_zip_download(review_files),
                file_name=f"{batch_id}_review_required_files.zip",
                mime="application/zip",
                key=f"download_review_{batch_id}",
            )
        else:
            st.button("Download Review Files (0)", disabled=True, key=f"download_review_disabled_{batch_id}")

    with download_col4:
        if final_files:
            st.download_button(
                label=f"Download Final Approved ({len(final_files)})",
                data=make_zip_download(final_files),
                file_name=f"{batch_id}_final_approved_files.zip",
                mime="application/zip",
                key=f"download_final_{batch_id}",
            )
        else:
            st.button("Download Final Approved (0)", disabled=True, key=f"download_final_disabled_{batch_id}")


def save_mapping_excel(results: list[dict], batch_id: str = "") -> Path:
    """Save the mapping output to an Excel file.

    Batch mapping files are appended during manual review so corrected rows do
    not erase the original auto-processing results for that batch.
    """
    output_path = batch_mapping_path(batch_id) if batch_id else EXCEL_DIR / f"document_label_mapping_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    dataframe = pd.DataFrame(results)
    dataframe = dataframe.reindex(columns=OUTPUT_COLUMNS)

    if batch_id and output_path.exists():
        try:
            existing_dataframe = pd.read_excel(output_path)
            dataframe = pd.concat([existing_dataframe, dataframe], ignore_index=True)
            dataframe = dataframe.reindex(columns=OUTPUT_COLUMNS)
        except Exception:
            pass

    dataframe.to_excel(output_path, index=False)
    return output_path


# ---------------------------------------------------------------------------
# Streamlit user interface
# ---------------------------------------------------------------------------

def main() -> None:
    st.set_page_config(page_title="Document Auto-Labelling MVP", layout="wide")
    ensure_project_folders()
    if "current_batch_id" not in st.session_state:
        st.session_state["current_batch_id"] = ""

    st.title("Document Auto-Labelling MVP")
    st.write("Rule-based OCR labelling for Purchase Invoices, POD documents, and Purchase Orders.")

    with st.sidebar:
        st.header("Folders")
        st.caption(f"Project folder: {APP_ROOT}")
        st.caption("On Streamlit Cloud, use the upload box in the main page. The path below is only the app's temporary server folder.")
        input_folder_text = st.text_input(
            "Advanced: input folder path",
            value=str(DEFAULT_INPUT_DIR),
            help="For local desktop use, place JPG, JPEG, PNG, and PDF files in this folder before processing.",
        )
        st.info("Original files are copied to backup before the app moves them.")
        st.header("Batch")
        current_sidebar_batch = st.session_state.get("current_batch_id", "")
        st.caption(f"Current batch: {current_sidebar_batch or 'No batch processed yet'}")
        if st.button("Start New Batch"):
            st.session_state["current_batch_id"] = create_batch_id()
            ensure_batch_folders(st.session_state["current_batch_id"])
            st.rerun()

        st.header("Reset")
        if st.button("Clear Input Queue"):
            removed = clear_folder_files(DEFAULT_INPUT_DIR, SUPPORTED_EXTENSIONS)
            st.session_state["last_uploaded_signature"] = ()
            st.success(f"Cleared {removed} input file(s).")

        if st.button("Clear Current Batch Review Files", disabled=not current_sidebar_batch):
            removed = clear_folder_files(batch_review_dir(current_sidebar_batch), SUPPORTED_EXTENSIONS)
            st.success(f"Cleared {removed} review file(s) from {current_sidebar_batch}.")

        if st.button("Clear OCR Cache"):
            removed = clear_folder_files(CACHE_DIR, {".json"})
            st.success(f"Cleared {removed} OCR cache file(s).")

        confirm_backup_delete = st.checkbox("I understand this will delete backup files.")
        if st.button("Clear Backup Originals", disabled=not confirm_backup_delete):
            removed = clear_folder_files(BACKUP_DIR)
            st.success(f"Cleared {removed} backup file(s).")

        st.header("Performance")
        processing_mode = st.selectbox(
            "Processing Mode",
            options=["Fast Mode", "Balanced Mode", "Deep Mode"],
            index=1,
            help="Fast avoids deep OCR. Balanced escalates only when needed. Deep is slowest.",
        )
        pdf_page_limit = st.selectbox("PDF Page Limit", options=["1", "2", "3", "All"], index=0)
        deep_scan_all_pdf_pages = st.checkbox("Deep scan all PDF pages", value=False)
        enable_threshold_ocr = st.checkbox("Enable threshold OCR", value=False)
        default_rotation = processing_mode in {"Balanced Mode", "Deep Mode"}
        enable_rotation_ocr = st.checkbox("Enable rotation OCR when needed", value=default_rotation)

    processing_settings = normalize_processing_settings(
        {
            "processing_mode": processing_mode,
            "pdf_page_limit": pdf_page_limit,
            "deep_scan_all_pdf_pages": deep_scan_all_pdf_pages,
            "enable_threshold_ocr": enable_threshold_ocr,
            "enable_rotation_ocr": enable_rotation_ocr,
        }
    )

    input_dir = Path(input_folder_text).expanduser()
    current_batch_id = st.session_state.get("current_batch_id", "")
    st.subheader("Upload Documents")
    st.caption("For the online app, upload files here. The server path in the sidebar is not a folder on your computer.")
    upload_mode = st.radio(
        "Upload mode",
        options=["Individual files", "Combined scan PDF coming soon"],
        horizontal=True,
    )
    if upload_mode == "Combined scan PDF coming soon":
        st.info("Combined scan PDF splitting is planned. For now, upload individual files or a PDF that should stay as one document.")
    uploaded_files = st.file_uploader(
        "Upload JPG, JPEG, PNG, or PDF files",
        type=["jpg", "jpeg", "png", "pdf"],
        accept_multiple_files=True,
        disabled=upload_mode == "Combined scan PDF coming soon",
    )

    uploaded_signature = tuple((uploaded_file.name, uploaded_file.size) for uploaded_file in uploaded_files or [])
    if "last_uploaded_signature" not in st.session_state:
        st.session_state["last_uploaded_signature"] = ()

    if uploaded_files and uploaded_signature != st.session_state["last_uploaded_signature"]:
        saved_files = save_uploaded_files(uploaded_files)
        st.session_state["last_uploaded_signature"] = uploaded_signature
        if saved_files:
            st.success(f"Added {len(saved_files)} uploaded file(s) to the processing queue.")
        else:
            st.warning("No supported files were added. Please upload JPG, JPEG, PNG, or PDF files.")

    files = find_supported_files(input_dir)
    ocr_ready, missing_tools = check_ocr_setup(files)
    auto_labelled_count = count_supported_files(batch_auto_labelled_dir(current_batch_id)) if current_batch_id else 0
    review_count = count_supported_files(batch_review_dir(current_batch_id)) if current_batch_id else 0
    final_count = count_supported_files(batch_final_approved_dir(current_batch_id)) if current_batch_id else 0
    excel_count = count_excel_files(EXCEL_DIR)

    col1, col2, col3, col4, col5 = st.columns(5)
    col1.metric("Files found", len(files))
    col2.metric("Auto Labelled", auto_labelled_count)
    col3.metric("Review folder", review_count)
    col4.metric("Final Approved", final_count)
    col5.metric("Excel folder", excel_count)

    st.subheader("Files Ready for Processing")

    if files:
        st.dataframe(
            pd.DataFrame({"File Name": [file.name for file in files]}),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.warning("No supported files found in the selected input folder.")

    if missing_tools:
        st.error("OCR setup is incomplete. Install the missing tools before processing this batch.")
        for missing_tool in missing_tools:
            st.write(f"- {missing_tool}")
        st.caption("See README.md for Windows installation steps. On macOS with Homebrew, run: brew install tesseract poppler")

    process_button = st.button("Process Documents", type="primary", disabled=not files or not ocr_ready)

    if process_button:
        batch_id = create_batch_id()
        st.session_state["current_batch_id"] = batch_id
        ensure_batch_folders(batch_id)
        results = []
        progress_bar = st.progress(0)
        status_text = st.empty()

        for index, file_path in enumerate(files, start=1):
            status_text.write(f"Processing {file_path.name} ({index} of {len(files)})")
            results.append(process_file(file_path, settings=processing_settings, batch_id=batch_id))
            progress_bar.progress(index / len(files))

        output_excel = save_mapping_excel(results, batch_id=batch_id)
        result_dataframe = pd.DataFrame(results)

        st.success(f"Processing complete for {batch_id}. Excel mapping created: {output_excel.name}")
        st.subheader("Processing Results")
        st.dataframe(result_dataframe, use_container_width=True, hide_index=True)

        with open(output_excel, "rb") as excel_file:
            st.download_button(
                label="Download Excel Mapping",
                data=excel_file,
                file_name=output_excel.name,
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )

        processed_downloads = [
            batch_auto_labelled_dir(batch_id) / result["New File Name"]
            for result in results
            if result.get("Status") == "Auto Labelled" and result.get("New File Name")
        ]
        review_downloads = [
            batch_review_dir(batch_id) / result["Original File Name"]
            for result in results
            if result.get("Status") == "Review Required" and result.get("Original File Name")
        ]

        if processed_downloads:
            st.download_button(
                label="Download Auto Labelled Files",
                data=make_zip_download(processed_downloads),
                file_name="auto_labelled_files.zip",
                mime="application/zip",
            )

        if review_downloads:
            st.download_button(
                label="Download Review Required Files",
                data=make_zip_download(review_downloads),
                file_name="review_required_files.zip",
                mime="application/zip",
            )

    current_batch_id = st.session_state.get("current_batch_id", "")
    st.divider()
    st.subheader("Downloads")

    download_batches = list_batch_ids()
    if current_batch_id and current_batch_id not in download_batches:
        download_batches.insert(0, current_batch_id)

    if download_batches:
        default_download_index = download_batches.index(current_batch_id) if current_batch_id in download_batches else 0
        selected_download_batch = st.selectbox(
            "Download batch",
            options=download_batches,
            index=default_download_index,
            help="Current batch is selected by default. Choose an older batch to download its files.",
        )
        render_batch_downloads(selected_download_batch)
    else:
        render_batch_downloads("")

    st.divider()
    st.subheader("Review & Verification")

    known_batches = list_batch_ids()
    if current_batch_id and current_batch_id not in known_batches:
        known_batches.insert(0, current_batch_id)

    if not known_batches:
        st.info("No review batches are available yet.")
        return

    review_top_col1, review_top_col2 = st.columns(2)
    with review_top_col1:
        default_batch_index = known_batches.index(current_batch_id) if current_batch_id in known_batches else 0
        selected_review_batch = st.selectbox(
            "Review batch",
            options=known_batches,
            index=default_batch_index,
            help="Current batch is selected by default. Choose an older batch only when you want to review old files.",
        )
    with review_top_col2:
        review_source = st.radio(
            "Review queue",
            options=["Auto Labelled", "Review Required"],
            horizontal=True,
            help="Auto Labelled files need approval before they enter Final Approved.",
        )

    selected_review_dir = batch_auto_labelled_dir(selected_review_batch) if review_source == "Auto Labelled" else batch_review_dir(selected_review_batch)
    review_files = find_supported_files(selected_review_dir)
    if not review_files:
        st.info(f"No files are waiting in {review_source} for {selected_review_batch}.")
        return

    selected_review_name = st.selectbox(
        "Review file",
        options=[file_path.name for file_path in review_files],
        help="Select a file from the selected queue.",
    )
    selected_review_file = selected_review_dir / selected_review_name

    mapped_analysis = find_mapping_analysis(selected_review_batch, selected_review_file, review_source)
    cached_review = load_cached_analysis(selected_review_file, processing_settings)
    if mapped_analysis:
        review_analysis = mapped_analysis
        review_analysis["OCR Text"] = cached_review.get("ocr_text", "") if cached_review else ""
    elif cached_review:
        review_analysis = cached_review["result"]
        review_analysis["Cache Used"] = "Yes"
        review_analysis["OCR Text"] = cached_review.get("ocr_text", "")
    else:
        review_analysis = filename_only_candidate(selected_review_file, processing_settings, time.time())
        review_analysis["OCR Text"] = ""
        review_analysis["Remarks"] = (review_analysis.get("Remarks", "") + "; Loaded filename-only suggestion. Use Re-run OCR from Advanced/Debug if needed.").strip("; ")

    document_type_options = ["POD", "Purchase Invoice", "Purchase Order"]
    suggested_type = review_analysis.get("Document Type", "POD")
    suggested_index = document_type_options.index(suggested_type) if suggested_type in document_type_options else 0
    suggested_number = review_analysis.get("Primary Number Used", "")
    if not suggested_number:
        suggested_number = (
            review_analysis.get("Extracted Invoice No", "")
            or review_analysis.get("Extracted PO No", "")
            or review_analysis.get("Extracted Order No", "")
        )

    left_col, right_col = st.columns([1.15, 0.85])
    with left_col:
        st.write("Document preview")
        render_document_preview(selected_review_file, f"preview_{selected_review_batch}_{review_source.replace(' ', '_')}")

    with right_col:
        st.write("Correction form")
        st.dataframe(
            pd.DataFrame(
                [
                    {
                        "Template": review_analysis.get("Template Detected", ""),
                        "Suggested Type": review_analysis.get("Document Type", ""),
                        "Suggested Number": suggested_number,
                        "Confidence": review_analysis.get("Confidence", ""),
                        "Status": review_analysis.get("Status", ""),
                    }
                ]
            ),
            use_container_width=True,
            hide_index=True,
        )
        if review_analysis.get("Remarks", ""):
            st.warning(str(review_analysis.get("Remarks", "")))

        manual_document_type = st.selectbox(
            "Correct document type",
            options=document_type_options,
            index=suggested_index,
        )

        manual_document_number = st.text_input("Document number", value=suggested_number)

        preview_invoice_no = manual_document_number if manual_document_type in {"POD", "Purchase Invoice"} else ""
        preview_order_no = manual_document_number if manual_document_type == "Purchase Order" else ""

        preview_name = build_new_filename(
            manual_document_type,
            preview_invoice_no,
            preview_order_no,
            preview_order_no,
            "",
            selected_review_file.suffix,
        )
        st.caption(f"Approved file name preview: {preview_name}")

        action_col1, action_col2 = st.columns(2)
        with action_col1:
            if st.button("Approve", type="primary", disabled=review_source != "Auto Labelled"):
                result, manual_excel = approve_current_filename(
                    selected_review_file,
                    selected_review_batch,
                    review_source,
                    analysis=review_analysis,
                    remarks="Auto-labelled file approved without edit",
                )
                st.success(f"Approved: {result['New File Name']}")
                st.write(f"Excel mapping updated: {manual_excel.name}")

        with action_col2:
            if st.button("Edit & Approve"):
                result, manual_excel = edit_and_approve_file(
                    selected_review_file,
                    manual_document_type,
                    manual_document_number,
                    batch_id=selected_review_batch,
                    source_label=review_source,
                )

                if result["Status"] == "Edited & Approved":
                    st.success(f"Approved with edits: {result['New File Name']}")
                    st.write(f"Excel mapping updated: {manual_excel.name}")
                else:
                    st.error(result["Remarks"] or "Edited approval could not be applied.")

        if st.button("Send to Review", disabled=review_source != "Auto Labelled"):
            result, manual_excel = send_auto_labelled_to_review(selected_review_file, selected_review_batch)
            st.warning(f"Moved to Review Required: {result['Original File Name']}")
            st.write(f"Excel mapping updated: {manual_excel.name}")

        with st.expander("Advanced / Debug"):
            rerun_ocr = st.button("Re-run OCR for this file")
            if rerun_ocr:
                with st.spinner("Re-running OCR for selected review file..."):
                    review_analysis = analyze_document(
                        selected_review_file,
                        include_ocr_text=True,
                        settings=processing_settings,
                        force_ocr=True,
                    )
            st.text_area("OCR text", value=review_analysis.get("OCR Text", ""), height=220)


if __name__ == "__main__":
    main()
