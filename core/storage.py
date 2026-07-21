"""
File-system, batch management, cache, Excel I/O, and zip utilities.

No OCR or classification logic lives here — only infrastructure.
"""

import hashlib
import io
import json
import shutil
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Optional

import pandas as pd

from core.config import (
    AUTO_LABELLED_DIR,
    BACKUP_DIR,
    CACHE_DIR,
    DEFAULT_INPUT_DIR,
    EXCEL_DIR,
    FINAL_APPROVED_DIR,
    OUTPUT_COLUMNS,
    REVIEW_DIR,
    SUPPORTED_EXTENSIONS,
    normalize_processing_settings,
)


# ---------------------------------------------------------------------------
# Project folder setup
# ---------------------------------------------------------------------------

def ensure_project_folders() -> None:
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


# ---------------------------------------------------------------------------
# Batch helpers
# ---------------------------------------------------------------------------

def create_batch_id() -> str:
    return f"Batch_{datetime.now().strftime('%Y%m%d_%H%M%S')}"


def batch_auto_labelled_dir(batch_id: str) -> Path:
    return AUTO_LABELLED_DIR / batch_id


def batch_processed_dir(batch_id: str) -> Path:
    return batch_auto_labelled_dir(batch_id)


def batch_review_dir(batch_id: str) -> Path:
    return REVIEW_DIR / batch_id


def batch_final_approved_dir(batch_id: str) -> Path:
    return FINAL_APPROVED_DIR / batch_id


def batch_mapping_path(batch_id: str) -> Path:
    return EXCEL_DIR / f"{batch_id}_mapping.xlsx"


def ensure_batch_folders(batch_id: str) -> None:
    batch_auto_labelled_dir(batch_id).mkdir(parents=True, exist_ok=True)
    batch_review_dir(batch_id).mkdir(parents=True, exist_ok=True)
    batch_final_approved_dir(batch_id).mkdir(parents=True, exist_ok=True)


def list_batch_ids() -> list[str]:
    batch_ids = set()
    for root in [AUTO_LABELLED_DIR, REVIEW_DIR, FINAL_APPROVED_DIR]:
        if root.exists():
            batch_ids.update(
                path.name
                for path in root.iterdir()
                if path.is_dir() and path.name.startswith("Batch_")
            )
    if EXCEL_DIR.exists():
        for excel_path in EXCEL_DIR.glob("Batch_*_mapping.xlsx"):
            batch_ids.add(excel_path.name.removesuffix("_mapping.xlsx"))
    return sorted(batch_ids, reverse=True)


# ---------------------------------------------------------------------------
# File discovery and counting
# ---------------------------------------------------------------------------

def find_supported_files(input_dir: Path) -> list[Path]:
    if not input_dir.exists() or not input_dir.is_dir():
        return []
    return sorted(
        fp for fp in input_dir.iterdir()
        if fp.is_file() and fp.suffix.lower() in SUPPORTED_EXTENSIONS
    )


def count_supported_files(folder: Path) -> int:
    return len(find_supported_files(folder))


def count_excel_files(folder: Path) -> int:
    return len(list(folder.glob("*.xlsx"))) if folder.exists() else 0


def clear_folder_files(folder: Path, extensions: Optional[set[str]] = None) -> int:
    if not folder.exists() or not folder.is_dir():
        return 0
    removed = 0
    for fp in folder.iterdir():
        if fp.is_file() and (extensions is None or fp.suffix.lower() in extensions):
            fp.unlink()
            removed += 1
    return removed


def check_ocr_setup(files: list[Path]) -> tuple[bool, list[str]]:
    missing = []
    if files and shutil.which("tesseract") is None:
        missing.append("Tesseract OCR is not installed or is not in PATH.")
    has_pdf = any(fp.suffix.lower() == ".pdf" for fp in files)
    if has_pdf and shutil.which("pdftoppm") is None:
        missing.append("Poppler is not installed or is not in PATH. PDF files need Poppler.")
    return not missing, missing


# ---------------------------------------------------------------------------
# File movement utilities
# ---------------------------------------------------------------------------

def unique_destination_path(folder: Path, filename: str) -> Path:
    destination = folder / filename
    if not destination.exists():
        return destination
    stem, suffix = destination.stem, destination.suffix
    counter = 2
    while True:
        candidate = folder / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


def backup_original(file_path: Path) -> Path:
    backup_path = unique_destination_path(BACKUP_DIR, file_path.name)
    shutil.copy2(file_path, backup_path)
    return backup_path


# ---------------------------------------------------------------------------
# Upload helper
# ---------------------------------------------------------------------------

def save_uploaded_files(uploaded_files) -> list[Path]:
    saved = []
    for uf in uploaded_files or []:
        name = Path(uf.name).name
        if Path(name).suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        dest = unique_destination_path(DEFAULT_INPUT_DIR, name)
        dest.write_bytes(uf.getbuffer())
        saved.append(dest)
    return saved


# ---------------------------------------------------------------------------
# Zip download
# ---------------------------------------------------------------------------

def make_zip_download(file_paths: list[Path]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for fp in file_paths:
            if fp.exists() and fp.is_file():
                zf.write(fp, arcname=fp.name)
    buf.seek(0)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# OCR result cache
# ---------------------------------------------------------------------------

def cache_key_for_file(file_path: Path, settings: dict) -> str:
    stat = file_path.stat()
    payload = {
        "file_name": file_path.name,
        "size": stat.st_size,
        "mtime": stat.st_mtime,
        "settings": normalize_processing_settings(settings),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def load_cached_analysis(file_path: Path, settings: dict):
    cache_path = CACHE_DIR / f"{cache_key_for_file(file_path, settings)}.json"
    if not cache_path.exists():
        return None
    try:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_cached_analysis(file_path: Path, settings: dict, result: dict, ocr_text: str) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache_path = CACHE_DIR / f"{cache_key_for_file(file_path, settings)}.json"
    cache_path.write_text(
        json.dumps({"result": result, "ocr_text": ocr_text}, ensure_ascii=True, indent=2),
        encoding="utf-8",
    )


# ---------------------------------------------------------------------------
# Excel mapping I/O
# ---------------------------------------------------------------------------

def save_mapping_excel(results: list[dict], batch_id: str = "") -> Path:
    if batch_id:
        output_path = batch_mapping_path(batch_id)
    else:
        output_path = EXCEL_DIR / f"document_label_mapping_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"

    df = pd.DataFrame(results).reindex(columns=OUTPUT_COLUMNS)

    if batch_id and output_path.exists():
        try:
            existing = pd.read_excel(output_path)
            df = pd.concat([existing, df], ignore_index=True).reindex(columns=OUTPUT_COLUMNS)
        except Exception:
            pass

    df.to_excel(output_path, index=False)
    return output_path


def mapping_row_to_analysis(row: dict) -> dict:
    return {col: ("" if pd.isna(row.get(col, "")) else row.get(col, "")) for col in OUTPUT_COLUMNS}


def find_mapping_analysis(batch_id: str, file_path: Path, source_label: str) -> dict:
    mapping_path = batch_mapping_path(batch_id)
    if not mapping_path.exists():
        return {}
    try:
        df = pd.read_excel(mapping_path).fillna("")
    except Exception:
        return {}

    new_col = df["New File Name"] if "New File Name" in df.columns else pd.Series([""] * len(df))
    orig_col = df["Original File Name"] if "Original File Name" in df.columns else pd.Series([""] * len(df))

    if source_label == "Auto Labelled":
        matches = df[new_col == file_path.name]
    else:
        matches = df[(orig_col == file_path.name) | (new_col == file_path.name)]

    if matches.empty:
        return {}
    return mapping_row_to_analysis(matches.iloc[-1].to_dict())
