"""
Per-user, per-review-day review progress + verdicts.

One JSON file per (review-day, user) under DN_PROGRESS (default
<PROJECT_ROOT>/progress/<day>/<user>.json). Drives the dashboard counts and makes
a review resumable ("Continue reviewing"); it auto-resets every 9am because the
review-day key (from auth.review_day) rolls over then. "Start a new session"
clears the current day's file.
"""
import json
import os
import threading
from pathlib import Path

from prod.config import PROJECT_ROOT, DOC_TYPES
from prod.auth import review_day

PROGRESS_DIR = Path(os.environ.get("DN_PROGRESS", str(PROJECT_ROOT / "progress")))
_LOCK = threading.Lock()


def _path(user: str, day: str | None = None) -> Path:
    return PROGRESS_DIR / (day or review_day()) / f"{user}.json"


def _empty() -> dict:
    return {"verdicts": {t: {} for t in DOC_TYPES}}


def load(user: str, day: str | None = None) -> dict:
    try:
        return json.loads(_path(user, day).read_text(encoding="utf-8"))
    except Exception:
        return _empty()


def record(user: str, doc_type: str, file: str, verdict: str, number: str) -> None:
    """Save a verdict locally (drives dashboard + resume). NOT pushed to the Sheet
    here — pushed=False until the reviewer explicitly pushes (see unpushed/mark)."""
    with _LOCK:
        data = load(user)
        data.setdefault("verdicts", {}).setdefault(doc_type.upper(), {})[file] = {
            "verdict": verdict, "number": number, "pushed": False}
        data["last"] = {"type": doc_type.upper(), "file": file}   # for "continue where I left off"
        p = _path(user); p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")


def unpushed(user: str) -> list[dict]:
    """Verdicts not yet pushed to the Sheet — what a 'Push to Server' sends."""
    out = []
    for t, files in load(user).get("verdicts", {}).items():
        for f, rec in files.items():
            if not rec.get("pushed"):
                out.append({"type": t, "file": f,
                            "number": rec.get("number", ""), "verdict": rec.get("verdict", "")})
    return out


def mark_pushed(user: str, keys: set) -> None:
    """Flag (type, file) pairs as pushed so a re-push never duplicates Sheet rows."""
    with _LOCK:
        data = load(user)
        for t, f in keys:
            if f in data.get("verdicts", {}).get(t, {}):
                data["verdicts"][t][f]["pushed"] = True
        p = _path(user); p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(data), encoding="utf-8")


def reset(user: str) -> None:
    with _LOCK:
        p = _path(user); p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(_empty()), encoding="utf-8")


def summary(user: str) -> dict:
    """Per-type reviewed count for the current review-day (dashboard 'X' of X/Y)."""
    v = load(user).get("verdicts", {})
    return {t: len(v.get(t, {})) for t in DOC_TYPES}
