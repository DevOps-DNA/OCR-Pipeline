"""
Doc-type registry — the single source of truth for per-type behaviour.

DECISION: drive everything from a config dict keyed by doc type, instead of
branching on `if doc_type == ...` all over the code.
WHY: the three document families (POD / PI / PO) differ in number format,
where the number sits on the page, and what file format they arrive in.
Encoding those differences as DATA (not control flow) means adding a new
template later = one dict entry, not edits across five modules. It also makes
the "user selects a type" requirement a clean lookup.
"""
import os
from pathlib import Path

# Dataset roots (the blended baby datasets — images + PDFs).
# Auto-detected: this file is <root>/my-python-app/prod/config.py, so the dataset
# root (which holds the BabyDataset * folders + generated CSVs) is three parents
# up. This makes it portable across machines (Windows dev box, Mac, Linux server)
# with no edit. Override with DN_PROJECT_ROOT on a server (e.g. /opt/dn/data).
_DEFAULT_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = Path(os.environ.get("DN_PROJECT_ROOT", str(_DEFAULT_ROOT)))

DOC_TYPES = {
    "POD": {
        "label": "Proof of Delivery",
        "dataset": PROJECT_ROOT / "BabyDataset POD",
        "field_name": "Invoice No",       # the value reviewers verify
        "extractor": "dn",                 # -> extract.py dispatch key
        # WHY zone=top: the DN invoice number is printed top-right of the challan.
        # We OCR the full page (the stamp/number can drift) but bias the number
        # search to the header text.
        "render_dpi": 200,
        "strict": r"^(?:DN/\d{2}-\d{2}/\d{3,4}|T\d{4,6})$",
        # zone = (left, top, right, bottom) as fractions — where the number sits.
        # DN invoice number is top-right of the challan.
        "zone": (0.40, 0.0, 1.0, 0.32),
    },
    "PI": {
        "label": "Purchase Invoice",
        "dataset": PROJECT_ROOT / "BabyDataset PI",
        "field_name": "Invoice No",
        "extractor": "supplier",           # SD/SI distributor invoice numbers
        # WHY higher DPI for PI: these are born-digital PDFs rendered small;
        # 220 DPI keeps the long SD/SI serial crisp without exploding memory.
        "render_dpi": 220,
        "strict": r"^(?:SD|SI)\d{8,14}$",
        "zone": (0.0, 0.0, 1.0, 0.35),     # Tax Invoice No is in the top header band
    },
    "PO": {
        "label": "Purchase Order",
        "dataset": PROJECT_ROOT / "BabyDataset PO",
        "field_name": "Order No",
        "extractor": "order",              # KGMC/PGI/GPO/numeric order numbers
        "render_dpi": 220,
        # PO number formats vary by buyer: plain digits (589), long rate-contract
        # serials (2510034990606), and short-prefix slash serials (250/7000140470).
        # See extract._PO_VALUE — kept in sync with the values the extractor emits.
        "strict": r"^(?:\d{1,4}[/\-]\d{5,14}|\d{2,14})$",
        "zone": (0.0, 0.0, 1.0, 0.45),     # ORDER NO / PO No. live in the header
    },
}

SUPPORTED_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".pdf"}

# Memory guard for PaddleOCR: cap the longest edge before OCR.
# WHY 1000: empirically the value that let PaddleOCR finish the POD baby set on
# 8 GB without MKL access-violation crashes. On a bigger server raise it for
# accuracy via DN_PADDLE_MAX_DIM (but it raises per-process RAM — keep the
# concurrent-worker math in pipeline._safe_workers in mind).
PADDLE_MAX_DIM = int(os.environ.get("DN_PADDLE_MAX_DIM", "1000"))

# Tesseract binary. On Linux (apt tesseract-ocr) it's just "tesseract" on PATH;
# on Windows it's the installed .exe. Override with DN_TESSERACT_CMD.
TESSERACT_CMD = os.environ.get(
    "DN_TESSERACT_CMD",
    r"C:\Program Files\Tesseract-OCR\tesseract.exe" if os.name == "nt" else "tesseract",
)


def doc_type_config(doc_type: str) -> dict:
    key = (doc_type or "").upper()
    if key not in DOC_TYPES:
        raise ValueError(f"Unknown doc type {doc_type!r}. Choose one of {list(DOC_TYPES)}.")
    return DOC_TYPES[key]
