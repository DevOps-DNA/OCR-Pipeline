"""
Upload intake log — what each user uploaded, pending the next OCR session.

Uploads are NOT OCR'd on the review box (it stays small/cheap). They are saved into
the dataset folder + recorded here, then picked up by the next OCR batch on the
16GB box (content-hash cache means only the new files actually run). One JSON file
per day under DN_UPLOADS (default <PROJECT_ROOT>/uploads/<day>.json).
"""
import json
import os
import threading
from datetime import datetime
from pathlib import Path

from prod.config import PROJECT_ROOT
from prod.auth import review_day

UPLOADS_DIR = Path(os.environ.get("DN_UPLOADS", str(PROJECT_ROOT / "uploads")))
_LOCK = threading.Lock()


def _path(day: str | None = None) -> Path:
    return UPLOADS_DIR / f"{day or review_day()}.json"


def _load(day: str | None = None) -> list:
    try:
        return json.loads(_path(day).read_text(encoding="utf-8"))
    except Exception:
        return []


def add(user: str, doc_type: str, file: str) -> dict:
    rec = {"user": user, "type": doc_type.upper(), "file": file,
           "at": datetime.now().isoformat(timespec="seconds"), "status": "pending OCR"}
    with _LOCK:
        items = _load()
        items.append(rec)
        p = _path(); p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(items, indent=2), encoding="utf-8")
    return rec


def listing(user: str | None = None) -> list:
    """All of today's uploads (admin) or just this user's."""
    items = _load()
    return items if user is None else [r for r in items if r.get("user") == user]
