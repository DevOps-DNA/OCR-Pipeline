"""
App-level auth — admin-managed users + signed-cookie sessions. No DB, no deps.

Sessions are STATELESS signed cookies: the cookie carries {user, exp} signed with
an HMAC secret, so they survive server restarts and need no session store. `exp`
is the next 9:00 AM (the daily review-window cutoff) — every session auto-expires
at 9am, so each morning users log in fresh for the new day's batch.

Users live in DN_USERS (default <PROJECT_ROOT>/users.json): {username: {salt, hash}}.
Passwords are pbkdf2-hmac-sha256 (100k iters, per-user salt). Add one with:

    python -m prod.auth adduser <name>        # prompts for a password

The signing secret is auto-generated once at DN_SESSION_SECRET_FILE (default
<PROJECT_ROOT>/.session_secret, mode 600).
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import sys
from datetime import datetime, timedelta
from pathlib import Path

from prod.config import PROJECT_ROOT

USERS_PATH = Path(os.environ.get("DN_USERS", str(PROJECT_ROOT / "users.json")))
_SECRET_PATH = Path(os.environ.get("DN_SESSION_SECRET_FILE", str(PROJECT_ROOT / ".session_secret")))


# --- daily 9am review window ------------------------------------------------
def next_9am(now: datetime | None = None) -> datetime:
    now = now or datetime.now()
    nine = now.replace(hour=9, minute=0, second=0, microsecond=0)
    return nine if now < nine else nine + timedelta(days=1)


def review_day(now: datetime | None = None) -> str:
    """Key for the current 9am→9am review window (its start date, ISO)."""
    now = now or datetime.now()
    nine = now.replace(hour=9, minute=0, second=0, microsecond=0)
    start = nine if now >= nine else nine - timedelta(days=1)
    return start.date().isoformat()


# --- users ------------------------------------------------------------------
def _load_users() -> dict:
    try:
        return json.loads(USERS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _hash_pw(pw: str, salt_hex: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt_hex), 100_000).hex()


def verify_login(username: str, password: str) -> bool:
    u = _load_users().get(username)
    return bool(u) and hmac.compare_digest(u["hash"], _hash_pw(password, u["salt"]))


def add_user(username: str, password: str, admin: bool = False) -> None:
    users = _load_users()
    salt = secrets.token_bytes(16).hex()
    users[username] = {"salt": salt, "hash": _hash_pw(password, salt), "admin": admin}
    USERS_PATH.parent.mkdir(parents=True, exist_ok=True)
    USERS_PATH.write_text(json.dumps(users, indent=2), encoding="utf-8")


def is_admin(username: str) -> bool:
    return bool(_load_users().get(username, {}).get("admin"))


# --- admin user management (all write users.json) ---------------------------
def _save_users(users: dict) -> None:
    USERS_PATH.parent.mkdir(parents=True, exist_ok=True)
    USERS_PATH.write_text(json.dumps(users, indent=2), encoding="utf-8")


def list_users() -> list:
    """Public view — usernames + admin flag only, never salt/hash."""
    return [{"username": n, "admin": bool(u.get("admin"))}
            for n, u in sorted(_load_users().items())]


def _admin_count(users: dict) -> int:
    return sum(1 for u in users.values() if u.get("admin"))


def delete_user(username: str) -> bool:
    users = _load_users()
    if username not in users:
        return False
    if users[username].get("admin") and _admin_count(users) <= 1:
        return False  # never remove the last admin
    del users[username]; _save_users(users); return True


def set_password(username: str, password: str) -> bool:
    users = _load_users()
    if username not in users:
        return False
    salt = secrets.token_bytes(16).hex()
    users[username]["salt"] = salt
    users[username]["hash"] = _hash_pw(password, salt)
    _save_users(users); return True


def rename_user(old: str, new: str) -> bool:
    users = _load_users()
    if old not in users or not new or new in users:
        return False
    users[new] = users.pop(old); _save_users(users); return True


def set_admin(username: str, admin: bool) -> bool:
    users = _load_users()
    if username not in users:
        return False
    if not admin and users[username].get("admin") and _admin_count(users) <= 1:
        return False  # demoting the last admin would lock everyone out
    users[username]["admin"] = bool(admin); _save_users(users); return True


# --- signed-cookie sessions -------------------------------------------------
def _secret() -> bytes:
    if _SECRET_PATH.exists():
        return _SECRET_PATH.read_bytes()
    s = secrets.token_bytes(32)
    try:
        _SECRET_PATH.write_bytes(s)
        os.chmod(_SECRET_PATH, 0o600)
    except Exception:
        pass
    return s


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def make_token(username: str) -> str:
    exp = int(next_9am().timestamp())
    payload = json.dumps({"u": username, "exp": exp}, separators=(",", ":")).encode()
    sig = hmac.new(_secret(), payload, hashlib.sha256).digest()
    return _b64(payload) + "." + _b64(sig)


def verify_token(token: str) -> str | None:
    """Return the username if the cookie is valid + unexpired, else None."""
    try:
        p, s = token.split(".", 1)
        payload = _unb64(p)
        if not hmac.compare_digest(_unb64(s), hmac.new(_secret(), payload, hashlib.sha256).digest()):
            return None
        d = json.loads(payload)
        if int(d["exp"]) < datetime.now().timestamp():
            return None
        return d["u"]
    except Exception:
        return None


def main():
    import getpass
    if len(sys.argv) >= 3 and sys.argv[1] == "adduser":
        admin = "--admin" in sys.argv[3:]
        pw = getpass.getpass(f"password for {sys.argv[2]}: ")
        if pw != getpass.getpass("confirm: "):
            print("passwords don't match"); sys.exit(1)
        add_user(sys.argv[2], pw, admin=admin)
        print(f"user '{sys.argv[2]}'{' (admin)' if admin else ''} saved to {USERS_PATH}")
    elif len(sys.argv) >= 3 and sys.argv[1] == "resetpass":
        # change ONLY the password — keeps the user's admin flag (recovery path)
        pw = getpass.getpass(f"new password for {sys.argv[2]}: ")
        if pw != getpass.getpass("confirm: "):
            print("passwords don't match"); sys.exit(1)
        print(f"reset '{sys.argv[2]}'" if set_password(sys.argv[2], pw) else f"no such user '{sys.argv[2]}'")
    else:
        print("usage: python -m prod.auth adduser <username> [--admin]\n"
              "       python -m prod.auth resetpass <username>")


if __name__ == "__main__":
    main()
