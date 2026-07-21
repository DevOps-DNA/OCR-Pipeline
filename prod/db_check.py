"""
Read-only validation against the master document list (an export of the
production Google Sheet: folder1=PODs, folder2=POs, folder3=PIs).

SAFETY: this NEVER touches the live Google Sheet. It reads a LOCAL CSV copy and
does membership lookups only. There is no write path anywhere in this module.
The production sheet and its formulas are not accessed.

Column mapping (DN docs - List Of 3 Files export):
  col 0  -> POD identifier (filename; extension stripped)   [Folder 1]
  col 5  -> PO / order number                               [Folder 2]
  col 9  -> PI invoice number                               [Folder 3]
Rows 1-2 are headers/blank.
"""
import csv
import os
import re
from functools import lru_cache
from pathlib import Path

# Local read-only export of the production sheet. Override with DN_DB_CSV on the
# server (point it at the uploaded export). The default is auto-detected relative
# to the repo: <root>/my-python-app/prod/db_check.py -> the export lives a sibling
# of the dataset root, under "<...>/Project 1/". Portable across Win/Mac/Linux.
_REPO_ROOT = Path(__file__).resolve().parents[2]          # "Mock Run for Benchmarking"
_DEFAULT_DB = (_REPO_ROOT.parent / "Project 1" /
               "DN docs - List Of  3 Files (POD, Order (from Hospital), Purchase).csv")
DB_CSV = Path(os.environ.get("DN_DB_CSV", str(_DEFAULT_DB)))
_COL = {"POD": 0, "PO": 5, "PI": 9}


# Noise found in the sheet's filename-style cells (all three columns):
#   "13692 D.N. ASSOCIATES.pdf"  "d.n asso 145651.pdf"  "174416-D.N.ASSOCIATE.pdf"
#   "23046 11.08.2025.jpeg"      "5949 D.N. ASSOCIATES (1).pdf"  "23021 1.jpg"
# vs LEGITIMATE alphanumeric IDs that must be kept whole: "MHTH17500047361",
# "NEPBWD-00232", "T26888", "SD2509081980". So: strip known noise, then keep the
# token with the most digits (handles number-at-end like "d.n asso 145651").
_EXT = re.compile(r"\.(pdf|jpe?g|png|tiff?|bmp)$", re.I)
_COMPANY = re.compile(r"d\.?\s*\.?\s*n\.?\s*asso(?:ciate)?s?", re.I)   # D.N. ASSOCIATES variants
_DATE = re.compile(r"\b\d{1,2}[.\-/]\d{1,2}[.\-/]\d{2,4}\b")
_COPY = re.compile(r"\(\s*\d+\s*\)")                                   # (1), (2)
_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-]*")


def _norm(s: str) -> str:
    s = _EXT.sub("", (s or "").strip())
    s = _COMPANY.sub(" ", s)
    s = _DATE.sub(" ", s)
    s = _COPY.sub(" ", s)
    toks = [t for t in _TOKEN.findall(s) if any(c.isdigit() for c in t)]
    if not toks:
        return re.sub(r"\s+", "", s).upper()
    best = max(toks, key=lambda t: (sum(c.isdigit() for c in t), len(t)))
    return best.strip("-").upper()


@lru_cache(maxsize=None)
def _valid_set(doc_type: str, db_path: str) -> frozenset:
    col = _COL[doc_type.upper()]
    vals = set()
    with open(db_path, encoding="utf-8", newline="") as f:
        for i, row in enumerate(csv.reader(f)):
            if i < 2:  # header + blank line
                continue
            if len(row) > col and row[col].strip():
                vals.add(_norm(row[col]))
    return frozenset(vals)


def in_db(doc_type: str, number: str, db_path: Path = DB_CSV) -> str:
    """Return 'YES' if the number is on record, 'NO' if not, '' if no number or
    the DB copy is unavailable. Lookup only — never modifies anything."""
    if not number:
        return ""
    db_path = Path(db_path)
    if not db_path.exists():
        return ""
    return "YES" if _norm(number) in _valid_set(doc_type.upper(), str(db_path)) else "NO"


def reload() -> None:
    """Drop the cached valid-number sets so the next lookup re-reads the local
    DB copy. Call this after the master sheet's exported CSV has been updated, so
    a UI 'Refresh' reflects the new data without restarting."""
    _valid_set.cache_clear()


def db_stats(doc_type: str, db_path: Path = DB_CSV) -> dict:
    db_path = Path(db_path)
    if not db_path.exists():
        return {"available": False}
    s = _valid_set(doc_type.upper(), str(db_path))
    return {"available": True, "count": len(s), "sample": sorted(list(s))[:3]}
