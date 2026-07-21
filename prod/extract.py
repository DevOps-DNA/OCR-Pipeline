"""
Type-aware number extraction — pure regex, no OCR, no file I/O.

DECISION: extract ONLY the number format that belongs to the selected doc type.
WHY: this is the biggest single lever against false positives. Running every
pattern on every document means a PO regex can fire on noise inside an invoice,
or a DN pattern can match a stray date. Because the user has already told us the
type, we restrict the search space to that type's grammar — fewer wrong hits,
and the ones we do get are far more trustworthy. Patterns are copied (not
imported from core.rules) so this module stays import-light inside the OCR
subprocess.
"""
import re

# --- POD: DN Associates invoice numbers -------------------------------------
_DN = re.compile(
    r"\b(?:DN|DNI|ON)\s*[/_\\\-\s]?\s*(\d{2})\s*[-/_\\\s]\s*(\d{2})\s*[-/_\\]?\s*(\d{3,5})\b",
    re.IGNORECASE,
)
_DN_LOOSE = re.compile(r"(?:DN|DNI)[/_\\-](\d{2})[-/_\\](\d{2})[-/_\\]?(\d{3,5})", re.IGNORECASE)
_T = re.compile(r"\b(T\d{4,6})\b")

# --- PI: ONLY the tax invoice number ----------------------------------------
# The distributor tax-invoice number is an SD/SI-prefixed serial (e.g.
# SD2509081980 — matches the file name). Accept it two ways: as the value after
# a "Tax Invoice No" label, or as the standalone SD/SI token. Nothing else.
_TAX_INV_LABEL = re.compile(
    r"tax\s*invoice\s*no\.?\s*[-–—:.#]*\s*((?:SD|SI)\d{6,14}|[A-Z0-9][A-Z0-9/\-]{3,19})",
    re.IGNORECASE,
)
_SUPPLIER = re.compile(r"\b((?:SD|SI)\d{8,14})\b", re.IGNORECASE)

# --- PO: the purchase-order number, printed after a "PO"/"ORDER" label -------
# The PO number is NOT in one fixed place, and both the LABEL and the VALUE
# FORMAT vary a lot across the buyers we actually see on the live box:
#   "ORDER NO – 589"                          plain 2-6 digit govt order number
#   "PO No. : 4918"                           hospital template, plain number
#   "Rate Contract P.O. No: 2510034990606"    13-digit rate-contract serial
#   "PO Number: 250/7000140470"               buyer PO: short prefix + / + serial
# Strategy: anchor on the LABEL and take the value that sits immediately after it
# ON THE SAME LINE. "Same line" is the key guard — we match horizontal whitespace
# only (_H), never a newline, so when the label's own value is on a different
# text run we return BLANK (and the caller re-OCRs) instead of latching onto a
# Quantity / Rate / Amount from the items table below. A blank is recoverable; a
# confidently-wrong quantity is not.
_H = r"[^\S\r\n]"                         # horizontal whitespace ONLY (never \n)
# A PO value is either a slash/hyphen serial (250/7000140470) or plain digits
# (589 … 2510034990606). Slashed form is tried first so it wins over the leading
# digit group. The trailing run must be ≥5 digits so a date ("28/07/2025") can't
# masquerade as a slashed PO number.
_PO_VALUE = r"(\d{1,4}[/\-]\d{5,14}|\d{2,14})"

# Label A — a "P.O."/"PO"/"Purchase Order" number field, with an OPTIONAL leading
# "Rate Contract". The "No / Number / #" token is optional (some print "PO : NN"),
# but a separator is REQUIRED so running prose ("this purchase order is valid…")
# and label-only rows ("PO Date", "PO Type", "PO Currency") can never match.
# SAP-style templates (Regency) print a COMPOSITE label "PO No/Date : NNN/ DATE" —
# the optional "/date" below absorbs the label half; the value regex then stops at
# the slash before the date because "/ 19.08.2025" fits neither value alternative.
# Bare "PO Date :" still can't match: the "/" is required before "date" here.
_PO_NO = re.compile(
    rf"\b(?:rate{_H}*contract{_H}*)?p\.?{_H}*o\.?{_H}*"
    rf"(?:n[o0]\.?|numbers?|nos?\.?|#)?{_H}*(?:/{_H}*date)?{_H}*[-–—=:.#]+{_H}*{_PO_VALUE}",
    re.IGNORECASE,
)
# Label B — the bare "ORDER NO – 589" / "ORDER - 707" govt template, where the
# field is its OWN line (optionally prefixed "PURCHASE"). Anchoring to line start
# (?m)^ is what stops a mid-line items-table cell like "1 Mask Order - 300" from
# feeding a quantity in; the required separator after the optional "No" is a
# second guard. NOTE: the comma-separated "Requisition No." list on hospital POs
# ("1308,1306,…") is an internal request id, NOT the purchase order, and is never
# labelled "P.O./ORDER".
_PO_ORDER_NO = re.compile(
    rf"(?m)^{_H}*(?:purchase{_H}+)?order{_H}*(?:n[o0]\.?)?{_H}*[-–—=:.#]+{_H}*(\d{{2,14}})\b",
    re.IGNORECASE,
)
_INV_LABEL = re.compile(
    r"(?:invoice\s*no\.?|inv\.?\s*no\.?|tax\s*invoice\s*no\.?)\s*[:\-#]?\s*([A-Za-z0-9][A-Za-z0-9/\-_]{2,20})",
    re.IGNORECASE,
)
_STOPWORDS = {"NO", "NUMBER", "DATE", "ORDER", "INVOICE", "PO", "P.O", "CHALLAN", "PARTY"}


def _norm_dn(a: str, b: str, serial: str) -> str:
    if len(serial) == 5:        # OCR digit-fusion guard: keep last 4 of a 5-digit serial
        serial = serial[-4:]
    return f"DN/{a}-{b}/{serial}"


def _extract_dn(text: str) -> tuple[str, str]:
    m = _DN.search(text)
    if m:
        return _norm_dn(*m.groups()), "DN"
    m = _T.search(text)
    if m:
        return m.group(1).upper(), "T"
    m = _INV_LABEL.search(text)
    if m:
        val = m.group(1).strip()
        fused = re.match(r"^(?:DN|DNI)[/_-]?(\d{2})[-/_](\d{2})(\d{4,5})$", val, re.IGNORECASE)
        if fused:
            return _norm_dn(*fused.groups()), "label"
    m = _DN_LOOSE.search(text)
    if m:
        return _norm_dn(*m.groups()), "DN-loose"
    return "", ""


def _extract_supplier(text: str) -> tuple[str, str]:
    # 1. value sitting right after the "Tax Invoice No" label (most precise)
    m = _TAX_INV_LABEL.search(text or "")
    if m:
        val = re.sub(r"\s+", "", m.group(1)).upper()
        if len(val) >= 4 and val not in _STOPWORDS:
            return val, "tax_invoice_no"
    # 2. standalone SD/SI tax-invoice serial
    m = _SUPPLIER.search(text or "")
    if m:
        return m.group(1).upper(), "SD/SI"
    return "", ""


# NCG/MPMMCC rate-contract POs: the PDF text layer serialises the ADDRESS COLUMN
# between the label and its value ("Rate Contract P.O. No:" … five lines …
# "2510042940605"), so the same-line rule can never see them together. Fallback:
# when that label is present anywhere, accept the page's bare 13-digit token —
# but ONLY if it is unambiguous (exactly one distinct candidate). Amounts carry
# commas/decimals, GSTINs are alphanumeric, phones are ≤11 digits, HSN is 8 —
# nothing else on these POs is 13 bare digits.
_RC_LABEL = re.compile(r"rate\s*contract\s*p\.?\s*o\.?\s*n[o0]", re.IGNORECASE)
_THIRTEEN = re.compile(r"\b\d{13}\b")

# Ramakrishna Mission / Vivekananda Polyclinic (PHARMY system):
#   "PO Num : PO/25/P12035" — the business number is the trailing serial (files
# arrive named 12035.pdf). "Num" defeats the generic label (which wants No/Number),
# and the P-prefixed value defeats the all-digit value regex, so it gets its own rule.
_PO_NUM_PHARMY = re.compile(
    rf"\bp\.?o\.?{_H}*num\w*{_H}*[-–—=:.#]*{_H}*PO{_H}*/{_H}*\d{{2}}{_H}*/{_H}*P?{_H}*(\d{{3,10}})\b",
    re.IGNORECASE,
)

# HLL Lifecare sourcing-division POs:
#   "Ref. No. and Date :  SD NOR / 25551790018181   Dated: 26/08/25"
# The Ref serial IS the PO number (files arrive named 25551790018181.pdf); the
# "Order No." column in the items table is an item code, not the order id. The
# "and date" in the label keeps Regency/Max "Ref /Quo No." rows from matching.
_HLL_REF = re.compile(
    rf"ref\.?{_H}*no\.?{_H}*and{_H}*date{_H}*:?{_H}*[A-Z][A-Z .]{{0,14}}/{_H}*(\d{{8,16}})\b",
    re.IGNORECASE,
)

# SGPGI Hospital Revolving Fund "Supply Order" (scanned, typewriter print):
#   "Supply Order No: PGI/HRF/Med-806/2022-23/252255"
# The per-order serial is the trailing digit run of the slashed identifier.
_SUPPLY_ORDER = re.compile(
    rf"supply{_H}*order{_H}*n[o0]\.?{_H}*[-–—=:.#]*{_H}*([A-Z0-9][A-Z0-9/\-.]*)",
    re.IGNORECASE,
)
_TRAILING_DIGITS = re.compile(r"(\d{3,10})\D*$")


def _extract_order(text: str) -> tuple[str, str]:
    # Template B: "PO No. : 5374" (single). Ignore the Requisition No. list.
    m = _PO_NO.search(text or "")
    if m:
        num = m.group(1)
        # SAP buyers print "PO Number: 200/8200000568" — the business PO number
        # is the 10-digit serial AFTER the company-code prefix (files arrive
        # named 8200000568.pdf, and the DN sheet stores the bare serial).
        if "/" in num or "-" in num:
            num = re.split(r"[/\-]", num)[-1]
        return num, "po_no"
    # Template A: "ORDER NO – 589" / "ORDER - 0694"
    m = _PO_ORDER_NO.search(text or "")
    if m:
        return m.group(1), "order_no"
    # Template D: PHARMY "PO Num : PO/25/P12035" -> trailing serial
    m = _PO_NUM_PHARMY.search(text or "")
    if m:
        return m.group(1), "po_num_pharmy"
    # Template E: HLL "Ref. No. and Date : SD NOR / 25551790018181"
    m = _HLL_REF.search(text or "")
    if m:
        return m.group(1), "hll_ref"
    # Template F: SGPGI "Supply Order No: PGI/HRF/Med-806/2022-23/252255"
    m = _SUPPLY_ORDER.search(text or "")
    if m:
        t = _TRAILING_DIGITS.search(m.group(1))
        if t:
            return t.group(1), "supply_order"
    # Template C: rate-contract label with a column-scrambled value (see above).
    if _RC_LABEL.search(text or ""):
        cands = set(_THIRTEEN.findall(text or ""))
        if len(cands) == 1:
            return cands.pop(), "rate_contract_13d"
    return "", ""


_DISPATCH = {"dn": _extract_dn, "supplier": _extract_supplier, "order": _extract_order}


def extract_number(text: str, extractor: str) -> tuple[str, str]:
    """Return (number, source) for the given extractor key ('dn'|'supplier'|'order')."""
    fn = _DISPATCH.get(extractor)
    if fn is None:
        raise ValueError(f"Unknown extractor {extractor!r}")
    return fn(text or "")
