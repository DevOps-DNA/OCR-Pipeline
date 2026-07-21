"""
Content-hash result cache (#3).

DECISION: key results by SHA-256 of the file BYTES (+ doc type), not by name.
WHY: with 200 users, the same document gets re-uploaded constantly (resends,
duplicates, retries). Hashing the content means an identical file is recognised
no matter what it's renamed to, and we return the stored result instantly —
zero OCR, zero memory. A renamed-but-identical scan is a cache hit; an edited
file is a miss (its bytes changed), so we never serve a stale answer.

Stored as one JSON file. For the server build this becomes a DB table, but the
get/put interface stays the same.
"""
import hashlib
import json
from pathlib import Path


def file_sha256(file_path: Path) -> str:
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


class ResultCache:
    def __init__(self, path: Path):
        self.path = path
        try:
            self.data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        except Exception:
            self.data = {}

    def key(self, file_path: Path, doc_type: str) -> str:
        return f"{doc_type.upper()}:{file_sha256(file_path)}"

    def get(self, key: str):
        return self.data.get(key)

    def put(self, key: str, result: dict) -> None:
        self.data[key] = result

    def save(self) -> None:
        try:
            self.path.write_text(json.dumps(self.data), encoding="utf-8")
        except Exception:
            pass
