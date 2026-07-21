"""
Paddle-anchored combination + colour label. Pure function, no OCR/I/O.

DECISIONS encoded here (each justified):

1. ANCHOR ON PADDLE, TESSERACT ONLY MODIFIES.
   WHY: on the measured 43-file run Paddle was 100% accurate; Tesseract was the
   weaker engine and added ZERO recall (never rescued a number Paddle missed).
   So a naive mean would let the weak engine drag a correct answer down. Paddle
   is the value; Tesseract may confirm (->green) or contradict (->red), but its
   silence is never a penalty.

2. GARBAGE-vs-REAL DISAGREEMENT.
   WHY: 3 of 5 "disagreements" in the run were Tesseract noise (T1200, "26-").
   Only treat it as a true conflict (RED) when the second engine produced a
   WELL-FORMED number for this doc type. Malformed second reads are demoted to
   "paddle only" so Tesseract stops crying wolf.

3. QR / DB hooks RAISE confidence, never silently override.
   WHY: a decoded QR or an authoritative DB hit is strong corroboration, but we
   never auto-accept — the human still gates every doc (no auto-accept policy).

Label -> meaning -> reviewer action:
   GREEN  : two independent signals agree            -> quick confirm
   YELLOW : single trustworthy source (Paddle / QR)  -> verify vs image
   ORANGE : only the weak engine fired               -> verify carefully
   RED    : genuine conflict or nothing extracted    -> scrutinise / pick / manual
"""
import re

LABEL_TEXT = {
    "GREEN": "Cross-confirmed",
    "YELLOW": "Single source — verify",
    "ORANGE": "Weak engine only — verify carefully",
    "RED": "Conflict / none — scrutinise",
    "GREY": "No extraction — manual",
}


def is_well_formed(number: str, strict_pattern: str) -> bool:
    return bool(number) and bool(re.match(strict_pattern, number))


def combine(
    paddle_no: str,
    tess_no: str,
    strict_pattern: str,
    qr_no: str = "",
    db_hit: bool | None = None,
) -> dict:
    """
    db_hit: True/False if an authoritative invoice DB was consulted, else None.
    qr_no:  number decoded from a barcode/QR on the page, else "".
    """
    p = (paddle_no or "").strip()
    t = (tess_no or "").strip()
    q = (qr_no or "").strip()

    # --- base decision from the two OCR engines -----------------------------
    if p and t and p == t:
        res = {"number": p, "confidence": 100, "label": "GREEN", "agreement": "both_agree"}
    elif p and t and p != t:
        if is_well_formed(t, strict_pattern):
            res = {"number": p, "confidence": 35, "label": "RED", "agreement": "disagree"}
        else:  # second read is noise, not a real competing answer
            res = {"number": p, "confidence": 80, "label": "YELLOW", "agreement": "paddle_only_noisy2nd"}
    elif p and not t:
        res = {"number": p, "confidence": 85, "label": "YELLOW", "agreement": "paddle_only"}
    elif t and not p:
        res = {"number": t, "confidence": 50, "label": "ORANGE", "agreement": "tess_only"}
    else:
        res = {"number": "", "confidence": 0, "label": "GREY", "agreement": "none"}

    # --- QR corroboration: exact digital match is the strongest signal ------
    if q and res["number"] and q == res["number"]:
        res["confidence"] = 100
        res["label"] = "GREEN"
        res["agreement"] += "+qr"
    elif q and not res["number"]:
        res = {"number": q, "confidence": 90, "label": "YELLOW", "agreement": "qr_only"}
    elif q and res["number"] and q != res["number"]:
        # QR is authoritative-ish and disagrees with OCR -> force scrutiny
        res["confidence"] = min(res["confidence"], 35)
        res["label"] = "RED"
        res["agreement"] += "+qr_conflict"

    # --- DB corroboration (authoritative issued-number list) ----------------
    if db_hit is True and res["number"]:
        res["confidence"] = min(100, res["confidence"] + 10)
        res["agreement"] += "+db"
    elif db_hit is False and res["number"]:
        # number not in the issued list -> very likely an OCR error or unknown doc
        res["confidence"] = min(res["confidence"], 40)
        if res["label"] in ("GREEN", "YELLOW"):
            res["label"] = "ORANGE"
        res["agreement"] += "+not_in_db"

    res["label_text"] = LABEL_TEXT[res["label"]]
    return res
