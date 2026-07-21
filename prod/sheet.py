"""
Append review results to a Google Sheet via a deployed Apps Script web-app webhook.

Set DN_SHEET_WEBHOOK to the Apps Script /exec URL (see deploy/apps_script.gs). No
Google Cloud / service account needed — the script receives the POST and appends a
row. Fire-and-forget + short timeout: a webhook hiccup must NEVER block a reviewer
or lose their verdict (the verdict is already persisted locally by prod.progress).
"""
import json
import os
import urllib.request

WEBHOOK = os.environ.get("DN_SHEET_WEBHOOK", "")


def append_rows(rows: list[dict], kind: str = "review") -> bool:
    """POST a BATCH of rows to the Sheet webhook in ONE call. kind='review' lands in
    the Reviews tab (the explicit 'Push to Server'); kind='upload' lands in the
    Uploads tab (intake log the admin watches). Returns True on 2xx, else False
    (never raises — local stores remain the source of truth)."""
    if not WEBHOOK or not rows:
        return False
    try:
        req = urllib.request.Request(
            WEBHOOK, data=json.dumps({"kind": kind, "rows": rows}).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=20) as r:
            return 200 <= r.status < 300
    except Exception:
        return False
