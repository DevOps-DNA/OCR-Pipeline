"""
Tiny zero-dependency web server (stdlib http.server) so the review UI can have a
working Refresh button. Serves the generated index + review pages, and exposes:

  GET /api/validate/<type>   -> re-reads the master-sheet copy and re-runs the
                                DB lookup on the already-extracted numbers, returns
                                fresh on-record / not-on-record figures. No OCR.

Refresh flow: update the Google Sheet -> re-export it to the local DB CSV
(prod/db_check.DB_CSV) -> tap Refresh in the UI. The lookup re-reads the CSV
(cache cleared) and the figures change instantly. The live sheet is never touched.

Run:  python3.11 -m prod.server     then open http://localhost:8000/
"""
import cgi
import csv
import http.server
import io
import json
import os
import socketserver
import subprocess
import sys
import threading
import urllib.parse
from functools import lru_cache
from http.cookies import SimpleCookie
from pathlib import Path

from prod import db_check, auth, progress, sheet, uploads
from prod.config import doc_type_config, SUPPORTED_EXT


_RENDER_LOCK = threading.Lock()


@lru_cache(maxsize=256)
def render_doc_image(doc_type: str, filename: str) -> bytes | None:
    """Render a document (image or PDF page 1) to JPEG bytes, on demand + cached.
    Serialized by _RENDER_LOCK: the server is threaded but pypdfium2 is NOT
    thread-safe (concurrent use segfaults — observed in this project). Cache hits
    skip the lock via lru_cache; only fresh renders queue."""
    with _RENDER_LOCK:
        return _render_uncached(doc_type, filename)


def _render_uncached(doc_type: str, filename: str) -> bytes | None:
    try:
        from PIL import Image
        cfg = doc_type_config(doc_type)
        path = Path(cfg["dataset"]) / Path(filename).name   # .name blocks path traversal
        if not path.exists():
            return None
        if path.suffix.lower() == ".pdf":
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(str(path))
            pages = [pdf[i].render(scale=150 / 72).to_pil().convert("RGB") for i in range(len(pdf))]
            pdf.close()
            if len(pages) == 1:
                img = pages[0]
            else:
                # multi-page PDF: stack every page vertically into one tall image so
                # the reviewer sees the WHOLE document (the number may be on page 2).
                gap = 10
                cw = max(p.width for p in pages)
                th = sum(p.height for p in pages) + gap * (len(pages) - 1)
                img = Image.new("RGB", (cw, th), (38, 38, 38))
                y = 0
                for p in pages:
                    img.paste(p, ((cw - p.width) // 2, y))
                    y += p.height + gap
        else:
            img = Image.open(path).convert("RGB")
        w, h = img.size
        if w > 1100:
            img = img.resize((1100, int(h * 1100 / w)), Image.LANCZOS)
        buf = io.BytesIO(); img.save(buf, format="JPEG", quality=82)
        return buf.getvalue()
    except Exception:
        return None

APP_DIR = Path(__file__).resolve().parent.parent
# Behind nginx in production bind to localhost (DN_HOST=127.0.0.1) and set
# DN_CORS_ORIGIN to your domain (or "" to drop the header — same-origin needs none).
HOST = os.environ.get("DN_HOST", "0.0.0.0")
PORT = int(os.environ.get("DN_PORT", "8000"))
CORS_ORIGIN = os.environ.get("DN_CORS_ORIGIN", "*")
TYPES = ("POD", "PI", "PO")


def validate(doc_type: str) -> dict:
    """Re-run the DB lookup on the stored extractions for one type."""
    db_check.reload()  # pick up an updated sheet export
    csvp = APP_DIR / f"prod_results_{doc_type}.csv"
    rows, on, off, none, total = {}, 0, 0, 0, 0
    if csvp.exists():
        with open(csvp, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                total += 1
                num = r.get("number", "")
                v = db_check.in_db(doc_type, num) if num else ""
                rows[r["file"]] = v
                if v == "YES":
                    on += 1
                elif v == "NO":
                    off += 1
                if not num:
                    none += 1
    return {"type": doc_type, "total": total, "on": on, "off": off, "none": none, "rows": rows}


def docs(doc_type: str) -> dict:
    """Full per-file list as JSON (for the React frontend). Includes the live DB
    lookup so the client gets statusText / isScrutinised ready to render."""
    db_check.reload()
    csvp = APP_DIR / f"prod_results_{doc_type}.csv"
    out = []
    if csvp.exists():
        with open(csvp, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                num = r.get("number", "")
                indb = db_check.in_db(doc_type, num) if num else ""
                txt = ("on record" if indb == "YES" else
                       "not on record — scrutinise" if indb == "NO" else
                       "no number" if not num else "not checked")
                out.append({
                    "id": r["file"], "type": doc_type, "filename": r["file"],
                    "extractedNumber": num or None, "in_db": indb,
                    "statusText": txt, "isScrutinised": indb == "NO",
                    "source": r.get("source", ""), "status": r.get("status", ""),
                    "imageUrl": "/img/" + doc_type + "/" + urllib.parse.quote(r["file"]),
                })
    return {"type": doc_type, "total": len(out), "docs": out}


def upload(user: str, doc_type: str, filename: str, data: bytes) -> dict:
    """QUEUE an uploaded scan: save it into the type's dataset folder, log the
    intake (per-user + Sheet 'Uploads' tab for the admin), and return a 'queued'
    confirmation. It is NOT OCR'd here — the review box stays small/cheap; the next
    OCR batch on the 16GB box picks it up (content-hash cache → only new files run)."""
    safe = Path(filename).name                       # block path traversal
    if not safe or Path(safe).suffix.lower() not in SUPPORTED_EXT:
        return {"error": f"unsupported file: {safe!r}"}
    dataset = Path(doc_type_config(doc_type)["dataset"])
    dataset.mkdir(parents=True, exist_ok=True)
    (dataset / safe).write_bytes(data)

    rec = uploads.add(user, doc_type, safe)          # per-user intake log
    sheet.append_rows([{"user": user, "type": doc_type.upper(), "file": safe,
                        "status": "pending OCR"}], kind="upload")   # admin visibility
    return {"ok": True, "queued": True, "upload": rec,
            "message": "Added to dataset — will be OCR’d in the next session."}


def _type_total(t: str) -> int:
    """Number of docs of this type (rows in its results CSV) — the 'Y' in X/Y."""
    csvp = APP_DIR / f"prod_results_{t}.csv"
    if not csvp.exists():
        return 0
    with open(csvp, encoding="utf-8") as f:
        return max(0, sum(1 for _ in f) - 1)


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=str(APP_DIR), **k)

    def log_message(self, *a):
        pass  # quiet

    def _json(self, obj, status: int = 200, cookie: str | None = None):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        if CORS_ORIGIN:
            self.send_header("Access-Control-Allow-Origin", CORS_ORIGIN)
            self.send_header("Access-Control-Allow-Credentials", "true")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _user(self) -> str | None:
        """The logged-in username from the signed session cookie, or None."""
        try:
            c = SimpleCookie(self.headers.get("Cookie", ""))
            tok = c["dn_session"].value if "dn_session" in c else ""
        except Exception:
            tok = ""
        return auth.verify_token(tok) if tok else None

    def _body_json(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
            return json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            return {}

    # ----------------------------------------------------------------- POST
    def do_POST(self):
        path = self.path.rstrip("/")
        # --- public auth endpoints ---
        if path == "/api/login":
            d = self._body_json()
            u = (d.get("username") or "").strip()
            if u and auth.verify_login(u, d.get("password") or ""):
                tok = auth.make_token(u)
                cookie = (f"dn_session={tok}; HttpOnly; Path=/; SameSite=Lax; "
                          f"Secure; Max-Age=86400")
                return self._json({"ok": True, "user": u, "admin": auth.is_admin(u),
                                   "expires_at": int(auth.next_9am().timestamp())}, cookie=cookie)
            return self._json({"ok": False, "error": "invalid credentials"}, status=401)
        if path == "/api/logout":
            return self._json({"ok": True}, cookie="dn_session=; Path=/; Max-Age=0")

        # --- everything below requires a session ---
        user = self._user()
        if not user:
            return self._json({"error": "auth required"}, status=401)

        if path == "/api/upload":
            ctype, _ = cgi.parse_header(self.headers.get("Content-Type", ""))
            if ctype != "multipart/form-data":
                return self._json({"error": "expected multipart/form-data"}, status=400)
            form = cgi.FieldStorage(fp=self.rfile, headers=self.headers,
                                    environ={"REQUEST_METHOD": "POST",
                                             "CONTENT_TYPE": self.headers["Content-Type"]})
            dt = (form.getvalue("doc_type") or "").upper()
            if dt not in TYPES:
                return self._json({"error": f"unknown type {dt}"}, status=400)
            item = form["file"] if "file" in form else None
            if item is None or not getattr(item, "filename", None):
                return self._json({"error": "no file provided"}, status=400)
            return self._json(upload(user, dt, item.filename, item.file.read()))

        if path == "/api/verdict":
            d = self._body_json()
            t = (d.get("type") or "").upper()
            f = d.get("file") or ""
            if t not in TYPES or not f:
                return self._json({"error": "bad verdict payload"}, status=400)
            # Save locally only (dashboard + resume). The Sheet is updated on an
            # explicit Push to Server, NOT automatically per verdict.
            progress.record(user, t, f, d.get("verdict") or "", d.get("number") or "")
            return self._json({"ok": True})

        if path == "/api/push":
            # Explicit Push to Server — batch every not-yet-pushed verdict to the
            # admin's Google Sheet in ONE webhook call; mark them so a re-push can't
            # duplicate rows. Local verdicts remain the source of truth on failure.
            items = progress.unpushed(user)
            if not items:
                return self._json({"ok": True, "pushed": 0, "message": "nothing new to push"})
            rows = [{"user": user, "type": it["type"], "file": it["file"],
                     "number": it["number"], "verdict": it["verdict"],
                     "in_db": db_check.in_db(it["type"], it["number"]) if it["number"] else ""}
                    for it in items]
            if sheet.append_rows(rows):
                progress.mark_pushed(user, {(it["type"], it["file"]) for it in items})
                return self._json({"ok": True, "pushed": len(rows)})
            return self._json({"ok": False, "error": "sheet webhook failed (DN_SHEET_WEBHOOK set?)",
                               "pending": len(rows)}, status=502)

        if path == "/api/session/new":
            progress.reset(user)
            return self._json({"ok": True})

        # ---- admin-only (server-side is_admin gate — never trust the client) ----
        if path.startswith("/api/admin/"):
            if not auth.is_admin(user):
                return self._json({"error": "admin only"}, status=403)
            d = self._body_json()
            if path == "/api/admin/user/create":
                u = (d.get("username") or "").strip()
                if not u or not (d.get("password") or ""):
                    return self._json({"error": "username + password required"}, status=400)
                auth.add_user(u, d["password"], admin=bool(d.get("admin")))
                return self._json({"ok": True})
            if path == "/api/admin/user/password":
                return self._json({"ok": auth.set_password(d.get("username") or "", d.get("password") or "")})
            if path == "/api/admin/user/rename":
                return self._json({"ok": auth.rename_user(d.get("username") or "", (d.get("newUsername") or "").strip())})
            if path == "/api/admin/user/admin":
                if auth.set_admin(d.get("username") or "", bool(d.get("admin"))):
                    return self._json({"ok": True})
                return self._json({"ok": False, "error": "at least one admin must remain"}, status=400)
            if path == "/api/admin/user/delete":
                target = d.get("username") or ""
                if target == user:
                    return self._json({"ok": False, "error": "can't delete yourself"}, status=400)
                if auth.delete_user(target):
                    return self._json({"ok": True})
                return self._json({"ok": False, "error": "at least one admin must remain"}, status=400)
            if path == "/api/admin/run-ocr":
                mode = "fresh" if (d.get("mode") == "fresh") else "cached"
                script = APP_DIR / "deploy" / "daily_ocr.sh"
                if not script.exists():
                    return self._json({"ok": False, "error": "daily_ocr.sh not deployed"}, status=501)
                try:
                    subprocess.Popen(["bash", str(script)] + (["--fresh"] if mode == "fresh" else []),
                                     cwd=str(APP_DIR), stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL, start_new_session=True)
                    return self._json({"ok": True, "mode": mode, "started": True})
                except Exception as exc:
                    return self._json({"ok": False, "error": str(exc)}, status=500)
            return self._json({"error": "unknown admin action"}, status=404)

        self.send_error(404)

    # ------------------------------------------------------------------ GET
    def do_GET(self):
        # session probe — drives the login screen vs the app
        if self.path.startswith("/api/me"):
            user = self._user()
            if not user:
                return self._json({"authed": False}, status=401)
            return self._json({"authed": True, "user": user, "admin": auth.is_admin(user),
                               "expires_at": int(auth.next_9am().timestamp())})

        # gate the rest of /api and /img behind a session
        if self.path.startswith("/api/") or self.path.startswith("/img/"):
            user = self._user()
            if not user:
                return self._json({"error": "auth required"}, status=401)

        if self.path.startswith("/api/admin/users"):
            if not auth.is_admin(self._user()):
                return self._json({"error": "admin only"}, status=403)
            return self._json({"users": auth.list_users()})
        if self.path.startswith("/api/admin/progress"):
            if not auth.is_admin(self._user()):
                return self._json({"error": "admin only"}, status=403)
            totals = {t: _type_total(t) for t in TYPES}
            per_user = {u["username"]: progress.summary(u["username"]) for u in auth.list_users()}
            return self._json({"totals": totals, "users": per_user})
        if self.path.startswith("/api/admin/export/"):
            if not auth.is_admin(self._user()):
                return self._json({"error": "admin only"}, status=403)
            t = self.path.rstrip("/").split("/")[-1].upper()
            csvp = APP_DIR / f"prod_results_{t}.csv"
            if t in TYPES and csvp.exists():
                body = csvp.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/csv")
                self.send_header("Content-Disposition", f"attachment; filename=prod_results_{t}.csv")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers(); self.wfile.write(body); return
            self.send_error(404); return
        if self.path.startswith("/api/uploads"):
            user = self._user()
            # admins see everyone's intake; reviewers see their own
            items = uploads.listing(None if auth.is_admin(user) else user)
            return self._json({"user": user, "admin": auth.is_admin(user), "uploads": items})
        if self.path.startswith("/api/progress"):
            user = self._user()
            s = progress.summary(user)
            vmap = progress.load(user).get("verdicts", {})
            types = {t: {"reviewed": s.get(t, 0), "total": _type_total(t),
                         # file -> verdict, so the UI can hydrate + resume at the
                         # first un-reviewed doc instead of restarting at #1
                         "files": {f: rec.get("verdict", "") for f, rec in vmap.get(t, {}).items()}}
                     for t in TYPES}
            return self._json({"user": user, "expires_at": int(auth.next_9am().timestamp()),
                               "types": types, "last": progress.load(user).get("last")})
        if self.path.startswith("/api/validate/"):
            t = self.path.rstrip("/").split("/")[-1].upper()
            if t in TYPES:
                return self._json(validate(t))
            return self._json({"error": f"unknown type {t}"})
        if self.path.startswith("/api/validate-all"):
            return self._json({t: validate(t) for t in TYPES})
        if self.path.startswith("/api/docs/"):
            t = self.path.rstrip("/").split("/")[-1].upper()
            return self._json(docs(t) if t in TYPES else {"error": f"unknown type {t}"})
        if self.path.startswith("/img/"):
            rest = self.path[len("/img/"):].split("?", 1)[0]
            parts = rest.split("/", 1)
            if len(parts) == 2 and parts[0].upper() in TYPES:
                data = render_doc_image(parts[0].upper(), urllib.parse.unquote(parts[1]))
                if data:
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Cache-Control", "max-age=3600")
                    self.end_headers()
                    self.wfile.write(data)
                    return
            self.send_error(404)
            return
        if self.path in ("/", ""):
            self.path = "/review_index.html"
        return super().do_GET()


class _ThreadingServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    """Threaded: one slow PDF render must not block every other reviewer.
    daemon_threads so a hung request can't prevent shutdown."""
    allow_reuse_address = True
    daemon_threads = True


def main():
    with _ThreadingServer((HOST, PORT), Handler) as httpd:
        print(f"Serving the review UI at http://{HOST}:{PORT}/  (Ctrl+C to stop)")
        print(f"Refresh re-reads: {db_check.DB_CSV}")
        httpd.serve_forever()


if __name__ == "__main__":
    main()
