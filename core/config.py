import os
import shutil
from pathlib import Path

# ---------------------------------------------------------------------------
# Tesseract auto-detection (must happen before pytesseract is used anywhere)
# ---------------------------------------------------------------------------

def _configure_tesseract() -> None:
    """Set pytesseract.tesseract_cmd if the binary isn't already on PATH."""
    if shutil.which("tesseract"):
        return  # already on PATH — nothing to do
    _WINDOWS_CANDIDATES = [
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        r"D:\Tesseract-OCR\tesseract.exe",
    ]
    for path in _WINDOWS_CANDIDATES:
        if os.path.isfile(path):
            try:
                import pytesseract
                pytesseract.pytesseract.tesseract_cmd = path
            except ImportError:
                pass
            return

_configure_tesseract()

# ---------------------------------------------------------------------------
# Paths — APP_ROOT is the project root (parent of this core/ package)
# ---------------------------------------------------------------------------

APP_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT_DIR = APP_ROOT / "01_Input_Files"
AUTO_LABELLED_DIR = APP_ROOT / "Auto_Labelled"
REVIEW_DIR = APP_ROOT / "03_Review_Required"
EXCEL_DIR = APP_ROOT / "04_Output_Excel"
BACKUP_DIR = APP_ROOT / "05_Backup_Originals"
CACHE_DIR = APP_ROOT / "06_OCR_Cache"
FINAL_APPROVED_DIR = APP_ROOT / "Final_Approved"

PROCESSED_DIR = AUTO_LABELLED_DIR  # compatibility alias

# ---------------------------------------------------------------------------
# Processing constants
# ---------------------------------------------------------------------------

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

# ---------------------------------------------------------------------------
# Processing settings helpers (here so both ocr.py and storage.py can import
# without creating a circular dependency)
# ---------------------------------------------------------------------------

def default_processing_settings() -> dict:
    return {
        "processing_mode": "Balanced Mode",
        "pdf_page_limit": "1",
        "deep_scan_all_pdf_pages": False,
        "enable_threshold_ocr": False,
        "enable_rotation_ocr": True,
    }


def normalize_processing_settings(settings=None) -> dict:
    merged = default_processing_settings()
    if settings:
        merged.update(settings)
    return merged
