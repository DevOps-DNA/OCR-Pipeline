"""
Domain rules, document patterns, field extraction, and classification logic.

No Streamlit, no file I/O, no OCR calls live here — pure business rules.
"""

import re
from datetime import datetime
from pathlib import Path

# ---------------------------------------------------------------------------
# Pattern constants
# ---------------------------------------------------------------------------

DOCUMENT_RULES = {
    "Purchase Invoice": ["invoice", "tax invoice", "invoice no", "invoice number", "bill no", "gstin", "amount payable"],
    "POD": ["proof of delivery", "pod", "delivered", "delivery challan", "receiver signature", "received by", "goods received"],
    "Purchase Order": ["purchase order", "po no", "po number", "p.o. no", "order number", "indent date", "indent detail", "supplier issue", "buyer", "vendor", "order date"],
}

POD_RECEIVING_INDICATORS = [
    "received by", "has been received", "received with thanks", "received the goods",
    "goods received", "material received", "items received", "received in good condition",
    "receiver signature", "recipient signature", "customer signature", "receiver sign",
    "hospital stamp", "customer stamp", "stamp", "seal", "acknowledged", "acknowledgement",
    "acknowledgment", "delivery received", "proof of delivery", "drugs in good condition",
    "rates verified", "batch verified", "qty verified", "quantity verified",
    "signature", "verified", "received and rates verified", "checked and verified",
    # GHL Pharma / hospital warehouse stamps
    "physical verification", "subjected to physical verification",
    "pharmacy ware house", "pharmacy warehouse", "store keeper", "storekeeper",
    "stock checked", "stock verified", "goods received store keeper",
    "material in pharmacy", "inward register",
]

SUPPLIER_ORIGIN_PATTERNS = [
    r"\bsun\s+pharma\s+distributors\s+ltd\b", r"\balembic\s+pharmaceuticals\b",
    r"\broche\b", r"\bmsd\b", r"\bbms\b", r"\bastrazeneca\b", r"\bnovartis\b",
    r"\bpfizer\b", r"\beli\s+lilly\b", r"\btakeda\b", r"\bsanofi\b", r"\bdr\.?\s+reddy\b",
    r"\blupin\b", r"\bmankind\b", r"\bcipla\b", r"\bzydus\b", r"\bemcure\b",
    r"\bbayer\b", r"\bgsk\b", r"\bboehringer\b", r"\breliance\s+life\s+sciences\b",
    r"\bnatco\b", r"\bbiocon\b", r"\babbott\b", r"\bbaxter\b", r"\bcfa\b",
    r"\bdistributor\b", r"\bmanufacturer\b",
]

KNOWN_CUSTOMER_PATTERNS = [
    ("Revolving Fund", r"\b(?:revolving\s+fund|hrf)\b"),
    ("Tata Memorial Hospital", r"\b(?:tata\s+memorial|mahamana.*cancer|mpmmcc)\b"),
    ("CGHS Wellness Center", r"\bcghs\s+wellness\s+cent(?:er|re)\b"),
    ("AD Office", r"\bad\s+office\b"),
    ("CGHS", r"\bcghs\b|\bcentral\s+government\s+health\s+scheme\b"),
    ("KGMU", r"\bkgmu\b|\bking\s+george"),
    ("KGMC", r"\bkgmc\b"),
    ("SGPGI", r"\bsgpgi\b"),
    ("PGI", r"\bpgi\b"),
    ("GHL", r"\bghl\b|\bglobal\s+health\s+limit(?:ed)?\b|\bghl\s+pharma\b"),
    ("SGPGIMS", r"\bsgpgims\b|\bsanjay\s+gandhi\s+post\s*graduate\b"),
    ("IHA Sanjay Gandhi", r"\biha\b.*\bsanjay\s+gandhi\b|\biha\s+sanjay\b"),
    ("Chandan Pharmacy", r"\bchandan\s+pharmacy\b"),
    ("Tender Palm Pharmacy", r"\btender\s+palm\b"),
    ("Amrit Pharmacy", r"\bamrit\s+pharmacy\b"),
    ("Yashoda", r"\byashoda\b"),
    ("Max", r"\bmax\b"),
    ("Medanta", r"\bmedanta\b"),
]

SUSPICIOUS_NUMBERS = {
    "party", "petrio1", "petrio2", "petri01", "petri02", "challan", "order",
    "number", "date", "action", "finalissue", "supplier", "dnassociates", "unknown",
}

PO_TITLE_PATTERNS = [
    r"\bpurchase\s+order\b", r"\bsupply\s+order\b", r"\bhospital\s+order\b",
    r"\border\s+copy\b", r"\bsupply\s+order\s+no\.?\b", r"\bpurchase\s+order\s+no\.?\b",
    r"\bpo\s+no\.?\b", r"\bp\.?\s*o\.?\s*no\.?\b", r"\bwork\s+order\b",
    r"\brate\s+contract\s+order\b",
]

PO_NUMBER_PATTERNS = [
    r"\bKGMC\s*[/_\\-]\s*HRF\s*[/_\\-]\s*\d{2,6}\b",
    r"\bPGI\s*[/_\\-]\s*HRF\s*[/_\\-]\s*Med\s*[-/_\\]?\s*\d{2,6}\s*[/_\\-]\s*\d{4}\s*[-/_\\]\s*\d{2}\s*[/_\\-]\s*\d{3,8}\b",
    r"\bHRF\s*[/_\\-]\s*GPO\s*[:/_\\-]\s*\d{4}\s*[/_\\-]\s*\d{3,8}\b",
    r"\bGPO\s*[:/_\\-]\s*\d{4}\s*[/_\\-]\s*\d{3,8}\b",
    r"\b242604\d{3,8}\b",
    r"\bD?262000\d{6,}\b",
    r"\b261000\d{6,}\b",
]

DN_INVOICE_PATTERNS = [
    r"\b(?:DN|DNI|ON)\s*[/_\\\-\s]?\s*(\d{2})\s*[-/_\\\s]\s*(\d{2})\s*[-/_\\\s]\s*(\d{3,5})\b",
    # D.N. Associates company-format invoices: T55434, T59859, etc.
    r"\b(T\d{4,6})\b",
]

GENERAL_INVOICE_PATTERNS = [
    r"\b(?:invoice|inv)\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
    r"\binvoice\s*sr\.?\s*no\.?\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
    r"\btax\s*invoice\s*no\.?\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
    r"\bbill\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
]

SUPPLIER_INVOICE_PATTERNS = [
    r"\bSD\d{8,14}\b",
    r"\bSI\d{8,14}\b",
]

TEMPLATE_PATTERNS = {
    "DN Associates Invoice / DN POD": [
        r"\bdn\s*associates\b", r"\bdnassociates\b", r"\bdn\s*associates\s+india\s+pvt",
        r"\bd\.n\.\s*associates\b",  # "D.N. ASSOCIATES" with dots
        r"\btax\s+invoice\b", r"\binvoice\s+no\b", r"\bgstin\b", r"\bhsn\s*/?\s*sac\b",
        r"\bbill\s+to\b", r"\bship\s+to\b",
    ],
    "CGHS / AD Office Supplier Issue Desk": [
        r"\bsupplier\s+issue\s+desk\b", r"\bcentral\s+government\s+health\s+scheme\b",
        r"\bcghs\b", r"\bad\s+office\b", r"\bministry\s+of\s+health\b",
        r"\bpatient\s+wise\s+indent\s+detail", r"\border\s+number\b", r"\bindent\s+date\b",
        r"\bfinal\s+issue\b", r"\bsupplied\s+details\s+cart\b", r"\bdelivery\s+location\b",
        r"\bmsd\s+distribution\s+counter\b",
    ],
    "Sun Pharma Distributor Invoice": [
        r"\bsun\s+pharma\s+distributors\s+ltd\b", r"\boriginal\s+for\s+buyer\b",
        r"\btax\s+invoice\s+no\b", r"\bSD\d{8,14}\b",
        r"\bcustomer\s+name\s*:\s*d\s*n\s+associates\b", r"\brecipient\b",
        r"\bbilled\s+to\b", r"\bconsignee\b", r"\bshipped\s+to\b",
    ],
    "Alembic Supplier Invoice": [
        r"\balembic\s+pharmaceuticals\s+limited\b", r"\balembic\b",
        r"\binvoice\s+sr\.?\s*no\b", r"\bSI\d{8,14}\b",
        r"\bship\s+to\s+d\s*n\s+associates\b", r"\bbill\s+to\s+d\s*n\s+associates\b",
    ],
    "Hospital Order / HRF / GPO": [
        r"\bpurchase\s+order\b", r"\bsupply\s+order\b", r"\bhospital\s+order\b",
        r"\border\s+copy\b", r"\bhrf\b", r"\bkgmc\s*/?\s*hrf\b", r"\bpgi\s*/?\s*hrf\b",
        r"\bpgi\s*/?\s*hrf\s*/?\s*med\b", r"\bhrf\s*/?\s*gpo\b", r"\bgpo\s*:",
        r"\brate\s+contract\s+order\b", r"\bwork\s+order\b",
    ],
    "Numeric Hospital / Corporate PO": [
        r"\b261000\d{6,}\b", r"\b262000\d{6,}\b", r"\bD262\d{6,}\b",
        r"\border\s+number\b", r"\bpurchase\s+order\b", r"\bsupply\s+order\b",
    ],
    "Generic Supplier Invoice": [
        r"\btax\s+invoice\b", r"\binvoice\s+no\b", r"\binv\s+no\b",
        r"\binvoice\s+sr\.?\s*no\b", r"\bgstin\b", r"\bhsn\b", r"\bcgst\b",
        r"\bsgst\b", r"\bigst\b", r"\btaxable\b", r"\boriginal\s+for\s+(?:buyer|recipient)\b",
    ],
}


# ---------------------------------------------------------------------------
# Text normalisation helpers
# ---------------------------------------------------------------------------

def filename_search_text(file_name: str) -> str:
    return re.sub(r"[_]+", "/", Path(file_name).stem)


def normalize_extracted_number(value: str) -> str:
    value = re.sub(r"\s+", "", value or "")
    return value.strip(":-#.,_ ")


def first_regex_match(patterns: list[str], text: str) -> str:
    for pattern in patterns:
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            value = match.group(1).strip()
            value = re.sub(r"\s+", " ", value).strip(":-#., ")
            if value and value.lower() not in {"order", "no", "number", "date", "invoice", "po", "p.o", "challan"}:
                return value
    return ""


# ---------------------------------------------------------------------------
# Invoice number extraction
# ---------------------------------------------------------------------------

def canonical_dn_invoice(year_a: str, year_b: str, serial: str) -> str:
    return f"DN/{year_a}-{year_b}/{serial}"


def dn_invoice_sort_key(invoice_no: str) -> tuple[int, int]:
    match = re.search(r"/(\d{3,5})$", invoice_no)
    serial_length = len(match.group(1)) if match else 0
    return serial_length, len(invoice_no)


def find_dn_invoice_candidates(text: str) -> list[str]:
    candidates = []
    for pattern in DN_INVOICE_PATTERNS:
        for match in re.finditer(pattern, text or "", flags=re.IGNORECASE):
            groups = match.groups()
            if len(groups) == 3:
                # Standard format: DN/26-27/XXXX
                year_a, year_b, serial = groups
                candidates.append(canonical_dn_invoice(year_a, year_b, serial))
            elif len(groups) == 1:
                # T-prefix format: T55434, T59859, etc. (D.N. Associates)
                candidates.append(groups[0].upper())
    return sorted(set(candidates), key=dn_invoice_sort_key, reverse=True)


def is_suspicious_number(value: str) -> bool:
    cleaned = re.sub(r"[^A-Za-z0-9]", "", value or "").lower()
    if cleaned in SUSPICIOUS_NUMBERS:
        return True
    return (
        bool(re.fullmatch(r"[A-Za-z]{3,}", cleaned))
        and not cleaned.startswith(("dn", "dni", "inv", "kgmc", "pgi", "gpo"))
    )


def find_general_invoice_candidates(text: str) -> list[str]:
    candidates = []
    for pattern in SUPPLIER_INVOICE_PATTERNS:
        for match in re.finditer(pattern, text or "", flags=re.IGNORECASE):
            candidates.append(match.group(0).upper())
    for pattern in GENERAL_INVOICE_PATTERNS:
        for match in re.finditer(pattern, text or "", flags=re.IGNORECASE):
            candidate = normalize_extracted_number(match.group(1))
            if candidate and not is_suspicious_number(candidate):
                candidates.append(
                    candidate.upper()
                    if re.match(r"^(?:SD|SI)\d+", candidate, flags=re.IGNORECASE)
                    else candidate
                )
    return candidates


def choose_invoice_number(ocr_text: str, file_name: str) -> tuple[str, str, str]:
    file_text = filename_search_text(file_name)
    file_dn = find_dn_invoice_candidates(file_text)
    ocr_dn = find_dn_invoice_candidates(ocr_text)

    if file_dn and ocr_dn:
        best_file, best_ocr = file_dn[0], ocr_dn[0]
        file_serial = best_file.rsplit("/", 1)[-1]
        ocr_serial = best_ocr.rsplit("/", 1)[-1]
        if best_file == best_ocr:
            return best_ocr, "OCR+FileName", ""
        if file_serial.startswith(ocr_serial) and len(file_serial) > len(ocr_serial):
            return best_file, "OCR+FileName", f"Corrected truncated OCR invoice number {best_ocr} using file name"
        return best_file, "FileName", f"Used file-name invoice number instead of OCR value {best_ocr}"

    if file_dn:
        return file_dn[0], "FileName", "Invoice number found in file name"
    if ocr_dn:
        best_ocr = ocr_dn[0]
        # Cross-check: if filename starts with a bare serial (e.g. "8061 14.05.2026.jpg")
        # and OCR misread the serial digits, prefer the filename serial
        stem = Path(file_name).stem
        fname_serial_match = re.match(r"^(\d{4,5})\b", stem)
        if fname_serial_match and best_ocr.startswith("DN/"):
            fname_serial = fname_serial_match.group(1)
            ocr_serial = best_ocr.rsplit("/", 1)[-1]
            if ocr_serial != fname_serial and len(ocr_serial) == len(fname_serial):
                year_part = best_ocr.rsplit("/", 1)[0]
                corrected = f"{year_part}/{fname_serial}"
                return corrected, "OCR+FileName", f"Corrected OCR serial {ocr_serial} to {fname_serial} using filename"
        return best_ocr, "OCR", ""

    general_ocr = find_general_invoice_candidates(ocr_text)
    if general_ocr:
        return general_ocr[0], "OCR", ""

    general_file = find_general_invoice_candidates(file_text)
    if general_file:
        return general_file[0], "FileName", "Invoice number found in file name"

    return "", "", ""


def extract_invoice_number(text: str) -> str:
    invoice_no, _, _ = choose_invoice_number(text, "")
    return invoice_no


# ---------------------------------------------------------------------------
# Order / PO number extraction
# ---------------------------------------------------------------------------

def canonical_order_number(value: str) -> str:
    value = normalize_extracted_number(value)
    if not value:
        return ""
    value = re.sub(r"(?i)^orderno", "", value)
    value = re.sub(r"(?i)^purchaseorder", "", value)
    value = value.strip(":-#.,_ ")
    upper = value.upper()
    upper = re.sub(r"KGMC[/_\\-]HRF[/_\\-]", "KGMC/HRF/", upper)
    upper = re.sub(r"PGI[/_\\-]HRF[/_\\-]MED[/_\\-]?", "PGI/HRF/Med-", upper, flags=re.IGNORECASE)
    upper = re.sub(r"HRF[/_\\-]GPO[:/_\\-]", "HRF/GPO:", upper)
    upper = re.sub(r"GPO[:/_\\-]", "GPO:", upper)
    return upper


def extract_po_number(text: str) -> str:
    patterns = [
        r"\bpgi\s*[/_\\-]\s*hrf\s*[/_\\-]\s*med\s*[-/_\\]?\s*\d{2,6}\s*[/_\\-]\s*\d{4}\s*[-/_\\]\s*\d{2}\s*[/_\\-]\s*\d{3,8}\b",
        r"\bkgmc\s*[/_\\-]\s*hrf\s*[/_\\-]\s*\d{2,6}\b",
        r"\bhrf\s*[/_\\-]\s*gpo\s*[:/_\\-]\s*\d{4}\s*[/_\\-]\s*\d{3,8}\b",
        r"\bgpo\s*[:/_\\-]\s*\d{4}\s*[/_\\-]\s*\d{3,8}\b",
        r"\border\s*(?:no\.?|number)?\s*[:\-#,]?\s*(242604\d{3,8})\b",
        r"\b242604\d{3,8}\b",
        r"\bd?262000\d{6,}\b",
        r"\b261000\d{6,}\b",
        r"\border\s*number\s+order\s*no\.?,?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bpurchase\s*order\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bsupply\s*order\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bhospital\s*order\s*(?:no\.?|number\.?|#)?\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bwork\s*order\s*(?:no\.?|number\.?|#)?\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\b(?:po|p\.o\.)\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bpurchase\s*order\s*[:\-#]\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\border\s*(?:no\.?|number\.?|ne)\s*[:\-#,]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
    ]
    for pattern in patterns:
        match = re.search(pattern, text or "", flags=re.IGNORECASE)
        if match:
            value = canonical_order_number(match.group(1) if match.groups() else match.group(0))
            if value and not is_suspicious_number(value):
                return value
    return ""


def extract_order_number(text: str) -> str:
    patterns = [
        r"\border\s*number\s+order\s*no\.?,?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\border\s*(?:no\.?|number\.?|#)\s*[:\-#,]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\border\s*[:\-#]\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bdelivery\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bchallan\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\b(?:pdcn|dc)\s*(?:no\.?|number\.?|#)?\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
        r"\bdn\s*(?:no\.?|number\.?|#)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9:\/\-_]{2,40})",
    ]
    return canonical_order_number(first_regex_match(patterns, text))


def choose_order_number(ocr_text: str, file_name: str) -> tuple[str, str]:
    file_text = filename_search_text(file_name)
    file_order = extract_po_number(file_text) or extract_order_number(file_text)
    ocr_order = extract_po_number(ocr_text) or extract_order_number(ocr_text)
    if file_order and ocr_order:
        return (ocr_order, "OCR+FileName") if file_order == ocr_order else (file_order, "FileName")
    if file_order:
        return file_order, "FileName"
    if ocr_order:
        return ocr_order, "OCR"
    return "", ""


# ---------------------------------------------------------------------------
# Date and customer extraction
# ---------------------------------------------------------------------------

def extract_date(text: str) -> str:
    date_patterns = [
        r"\b(\d{1,2}/\d{1,2}/\d{2,4})\b", r"\b(\d{1,2}-\d{1,2}-\d{2,4})\b",
        r"\b(\d{1,2}\.\d{1,2}\.\d{2,4})\b", r"\b(\d{4}/\d{1,2}/\d{1,2})\b",
        r"\b(\d{4}-\d{1,2}-\d{1,2})\b", r"\b(\d{4}\.\d{1,2}\.\d{1,2})\b",
        r"\b(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\s+\d{2,4})\b",
    ]
    raw = first_regex_match(date_patterns, text)
    if not raw:
        return ""
    for fmt in [
        "%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%d/%m/%y", "%d-%m-%y", "%d.%m.%y",
        "%Y/%m/%d", "%Y-%m-%d", "%Y.%m.%d", "%d %b %Y", "%d %B %Y", "%d %b %y", "%d %B %y",
    ]:
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return raw


def clean_customer_name(customer: str) -> str:
    customer = re.sub(r"\s+", " ", customer).strip()
    customer = re.sub(r"\b(?:i\.ac\.in|bac|inv|tied|ont|final\s+issue|supplier|action|delivery\s+location)\b", " ", customer, flags=re.IGNORECASE)
    customer = re.sub(r"\S+@\S+", " ", customer)
    customer = re.sub(r"[^A-Za-z0-9 &.,()\/\-]", " ", customer)
    customer = re.sub(r"\s+", " ", customer).strip()
    customer = re.split(r"\b(?:date|invoice|po|order|gstin|phone|mobile)\b", customer, flags=re.IGNORECASE)[0]
    customer = customer.strip(":-#., ")
    return customer if len(customer) >= 3 else ""


def extract_customer_name(text: str) -> str:
    for name, pattern in KNOWN_CUSTOMER_PATTERNS:
        if re.search(pattern, text or "", flags=re.IGNORECASE | re.DOTALL):
            return name
    patterns = [r"\b(?:customer\s*name|hospital\s*name|bill\s*to|ship\s*to|consignee|customer|hospital)\s*[:\-]?\s*([A-Za-z0-9 &.,()\/\-]{3,80})"]
    customer = first_regex_match(patterns, text)
    if customer:
        return clean_customer_name(customer)
    for line in text.splitlines():
        clean = line.strip()
        if "hospital" in clean.lower() and len(clean) <= 80:
            return clean_customer_name(clean)
    return ""


# ---------------------------------------------------------------------------
# Document type detection helpers
# ---------------------------------------------------------------------------

def detect_po_indicators(text: str, file_name: str) -> tuple[bool, str]:
    combined = f"{text}\n{file_name}\n{filename_search_text(file_name)}"
    found = []
    for pattern in PO_TITLE_PATTERNS + PO_NUMBER_PATTERNS:
        match = re.search(pattern, combined, flags=re.IGNORECASE)
        if match:
            found.append(match.group(0).strip())
    return bool(found), "; ".join(dict.fromkeys(found))


def detect_template(text: str, file_name: str) -> tuple[str, str, int]:
    combined = f"{text}\n{file_name}\n{filename_search_text(file_name)}"
    scores, hits = {}, {}
    for name, patterns in TEMPLATE_PATTERNS.items():
        matched = []
        for p in patterns:
            m = re.search(p, combined, flags=re.IGNORECASE | re.DOTALL)
            if m:
                matched.append(m.group(0).strip())
        scores[name] = len(matched)
        hits[name] = "; ".join(dict.fromkeys(matched))

    cghs_specific = re.search(
        r"\bsupplier\s+issue\s+desk\b|\bpatient\s+wise\s+indent\b|\bfinal\s+issue\b|"
        r"\bsupplied\s+details\s+cart\b|\bmsd\s+distribution\s+counter\b|\bad\s+office\b|"
        r"\b242604\d{3,8}\b",
        combined, flags=re.IGNORECASE | re.DOTALL,
    )
    cghs_filename = re.search(r"\bcghs\b.*\border\b|\border\b.*\bcghs\b", file_name, flags=re.IGNORECASE) is not None
    if (scores["CGHS / AD Office Supplier Issue Desk"] >= 2 and cghs_specific) or cghs_filename:
        return "CGHS / AD Office Supplier Issue Desk", hits["CGHS / AD Office Supplier Issue Desk"], 100

    if scores["Sun Pharma Distributor Invoice"] >= 2 or re.search(r"\bSD\d{8,14}\b", combined, flags=re.IGNORECASE):
        return "Sun Pharma Distributor Invoice", hits["Sun Pharma Distributor Invoice"], 95

    if scores["Alembic Supplier Invoice"] >= 2 or re.search(r"\bSI\d{8,14}\b", combined, flags=re.IGNORECASE):
        return "Alembic Supplier Invoice", hits["Alembic Supplier Invoice"], 95

    if re.search(r"\b(?:D?262000|261000)\d{6,}\b", combined, flags=re.IGNORECASE):
        return "Numeric Hospital / Corporate PO", hits["Numeric Hospital / Corporate PO"], 85

    hospital_strong = re.search(
        r"\bpurchase\s+order\b|\bsupply\s+order\b|\bhospital\s+order\b|\border\s+copy\b|"
        r"\bwork\s+order\b|\brate\s+contract\s+order\b|\bPGI\s*[/_\\-]\s*HRF|"
        r"\bHRF\s*[/_\\-]\s*GPO|\bGPO\s*:",
        combined, flags=re.IGNORECASE,
    )
    if scores["Hospital Order / HRF / GPO"] >= 2 and hospital_strong:
        return "Hospital Order / HRF / GPO", hits["Hospital Order / HRF / GPO"], 90

    has_dn_name = re.search(r"\bdn\s*associates\b|\bdnassociates\b", combined, flags=re.IGNORECASE) is not None
    has_dn_number = bool(find_dn_invoice_candidates(combined))
    if (has_dn_name and scores["DN Associates Invoice / DN POD"] >= 2) or has_dn_number:
        return "DN Associates Invoice / DN POD", hits["DN Associates Invoice / DN POD"], 90

    if scores["Generic Supplier Invoice"] >= 4:
        return "Generic Supplier Invoice", hits["Generic Supplier Invoice"], 80

    return "Unknown", "", 0


def detect_invoice_indicator(text: str) -> tuple[bool, str]:
    lowered = text.lower()
    keywords = [
        "tax invoice", "invoice no", "inv no", "gstin", "hsn/sac", "hsn\\sac",
        "cgst", "sgst", "igst", "taxable", "total amount", "bill to", "ship to",
        "original for buyer", "original for recipient", "invoice sr.no",
    ]
    found = [k for k in keywords if k in lowered]
    return bool(found), "; ".join(found)


def detect_supplier_invoice_origin(text: str, file_name: str) -> tuple[bool, str]:
    combined = f"{text}\n{file_name}\n{filename_search_text(file_name)}"
    found = []
    for pattern in SUPPLIER_ORIGIN_PATTERNS:
        m = re.search(pattern, combined, flags=re.IGNORECASE | re.DOTALL)
        if m:
            found.append(m.group(0).strip())
    if re.search(r"\b(?:SD|SI)\d{8,14}\b", combined, flags=re.IGNORECASE):
        found.append("Supplier invoice number SD/SI")
    issued_to_dn_patterns = [
        r"\bbill\s+to\s*:?.{0,80}\bd\s*n\s+associates\b",
        r"\bship\s+to\s*:?.{0,80}\bd\s*n\s+associates\b",
        r"\bcustomer\s+name\s*:?.{0,80}\bd\s*n\s+associates\b",
        r"\brecipient\s*/?\s*billed\s+to\s*:?.{0,80}\bd\s*n\s+associates\b",
        r"\bconsignee\s*/?\s*shipped\s+to\s*:?.{0,80}\bd\s*n\s+associates\b",
        r"\bbilled\s+to\s*:?.{0,80}\bd\s*n\s+associates\b",
        r"\bshipped\s+to\s*:?.{0,80}\bd\s*n\s+associates\b",
    ]
    issued_to_dn = any(re.search(p, combined, flags=re.IGNORECASE | re.DOTALL) for p in issued_to_dn_patterns)
    invoice_found, invoice_indicator = detect_invoice_indicator(combined)
    if issued_to_dn and invoice_found and not find_dn_invoice_candidates(combined):
        found.append(f"Issued to DN Associates: {invoice_indicator}")
    return bool(found), "; ".join(dict.fromkeys(found))


def is_dn_invoice_number(invoice_no: str) -> bool:
    invoice_no = (invoice_no or "").strip()
    # Matches DN/26-27/XXXX style or T-prefix (D.N. Associates company format)
    return (
        re.match(r"^DN(?:[\s:/\\_-]|\d)", invoice_no, flags=re.IGNORECASE) is not None
        or re.match(r"^T\d{4,6}$", invoice_no) is not None
    )


def detect_dn_own_invoice_origin(text: str, file_name: str, invoice_no: str) -> tuple[bool, str]:
    combined = f"{text}\n{file_name}\n{filename_search_text(file_name)}"
    found = []
    if re.search(
        r"\bdn\s*associates\b|\bdnassociates\b|\bdn\s+associates\s+india\s+pvt\s+ltd\b"
        r"|\bd\.n\.\s*associates\b",  # "D.N. ASSOCIATES" with dots
        combined, flags=re.IGNORECASE,
    ):
        found.append("DN Associates name")
    if re.search(r"\be\s*[- ]?\s*4\s+phase\s+ii\s+transport\s+nagar\b", combined, flags=re.IGNORECASE):
        found.append("E-4 Phase II Transport Nagar")
    if is_dn_invoice_number(invoice_no) or find_dn_invoice_candidates(combined):
        found.append("DN-style invoice number")
    return bool(found), "; ".join(dict.fromkeys(found))


def is_invoice_like_text(text: str) -> bool:
    lowered = text.lower()
    return any(s in lowered for s in ["tax invoice", "gst invoice", "invoice no", "invoice number", "inv no", "gstin", "cgst", "sgst", "taxable", "irn no", "ack no"])


def has_receiving_confirmation(text: str) -> bool:
    lowered = text.lower()
    if any(ind in lowered for ind in POD_RECEIVING_INDICATORS):
        return True
    patterns = [
        r"\breceiv(?:ed|ing)\b.{0,40}\b(?:goods|material|item|stock|qty|quantity|signature|sign|stamp|seal)\b",
        r"\b(?:goods|material|item|stock|qty|quantity)\b.{0,40}\breceiv(?:ed|ing)\b",
        r"\b(?:drug|drugs|medicine|medicines|product|products)\b.{0,80}\b(?:good\s+condition|receiv(?:ed|ing))\b",
        r"\bhas\s+been\s+receiv(?:ed|ing)\b",
        r"\b(?:signed|signature|stamp|seal)\b.{0,40}\b(?:customer|hospital|receiver|recipient)\b",
        r"\b(?:customer|hospital|receiver|recipient)\b.{0,40}\b(?:signed|signature|stamp|seal)\b",
    ]
    return any(re.search(p, lowered, flags=re.IGNORECASE | re.DOTALL) for p in patterns)


def detect_pod_indicator(text: str, invoice_no: str, file_name: str) -> tuple[bool, str]:
    dn_found, dn_indicator = detect_dn_own_invoice_origin(text, file_name, invoice_no)
    if dn_found and has_receiving_confirmation(text):
        return True, f"{dn_indicator}; receiving proof"
    return False, ""


# ---------------------------------------------------------------------------
# Document classification
# ---------------------------------------------------------------------------

def classify_document(text: str, file_name: str, invoice_no: str) -> dict:
    template_name, template_indicator, _ = detect_template(text, file_name)
    po_found, po_indicator = detect_po_indicators(text, file_name)
    invoice_found, invoice_indicator = detect_invoice_indicator(text)
    pod_found, pod_indicator = detect_pod_indicator(text, invoice_no, file_name)
    supplier_found, supplier_indicator = detect_supplier_invoice_origin(text, file_name)
    dn_found, dn_indicator = detect_dn_own_invoice_origin(text, file_name, invoice_no)
    receiving = has_receiving_confirmation(text)
    remarks = []

    base = {"template": template_name, "template_indicator": template_indicator}

    if template_name in {"CGHS / AD Office Supplier Issue Desk", "Hospital Order / HRF / GPO", "Numeric Hospital / Corporate PO"} or po_found:
        if receiving:
            remarks.append("Hospital order detected; stamp/signature/received/verified text ignored")
        if invoice_found:
            remarks.append("Classification conflict: hospital/order indicators + invoice indicators; Purchase Order selected")
        return {**base, "document_type": "Purchase Order", "type_score": 55,
                "rule": f"Hospital/order origin priority: {template_indicator or po_indicator}",
                "po_indicator": template_indicator or po_indicator, "pod_indicator": pod_indicator,
                "invoice_indicator": invoice_indicator, "remarks": remarks}

    if supplier_found or template_name in {"Sun Pharma Distributor Invoice", "Alembic Supplier Invoice"}:
        if receiving:
            remarks.append("Supplier invoice issued to DN; POD indicators ignored")
        return {**base, "document_type": "Purchase Invoice", "type_score": 55,
                "rule": f"Supplier/manufacturer invoice origin: {supplier_indicator or template_name}",
                "po_indicator": po_indicator, "pod_indicator": pod_indicator,
                "invoice_indicator": supplier_indicator or template_indicator or invoice_indicator,
                "remarks": remarks}

    if dn_found and receiving:
        return {**base, "document_type": "POD", "type_score": 55,
                "rule": f"DN Associates own invoice + receiving proof: {pod_indicator or dn_indicator}",
                "po_indicator": po_indicator, "pod_indicator": pod_indicator or "Receiving proof",
                "invoice_indicator": invoice_indicator or template_indicator, "remarks": remarks}

    if dn_found:
        remarks.append("DN invoice found but receiving proof not confirmed")
        return {**base, "document_type": "Possible POD / DN Invoice", "type_score": 45,
                "rule": f"DN Associates own invoice found without receiving proof: {dn_indicator}",
                "po_indicator": "", "pod_indicator": "Receiving proof not confirmed",
                "invoice_indicator": invoice_indicator, "remarks": remarks}

    if template_name == "Generic Supplier Invoice" or invoice_found:
        if receiving:
            remarks.append("Only receiving text found, no DN invoice format; Purchase Invoice selected by generic invoice rule")
        return {**base, "document_type": "Purchase Invoice", "type_score": 45,
                "rule": f"Generic invoice rule: {template_indicator or invoice_indicator}",
                "po_indicator": "", "pod_indicator": "", "invoice_indicator": template_indicator or invoice_indicator,
                "remarks": remarks}

    if receiving:
        remarks.append("Only receiving text found, no DN invoice format")

    return {**base, "document_type": "Unknown", "type_score": 0,
            "rule": "No strong PO, POD, or invoice indicator found",
            "po_indicator": "", "pod_indicator": "", "invoice_indicator": "", "remarks": remarks}


def identify_document_type(text: str, file_name: str = "", invoice_no: str = "") -> tuple[str, int, str]:
    if not invoice_no:
        invoice_no, _, _ = choose_invoice_number(text, file_name)
    c = classify_document(text, file_name, invoice_no)
    return c["document_type"], c["type_score"], c["rule"]


# ---------------------------------------------------------------------------
# Primary number selection and confidence scoring
# ---------------------------------------------------------------------------

def choose_primary_number(document_type: str, order_no: str, invoice_no: str, po_no: str) -> str:
    if document_type in {"POD", "Purchase Invoice"}:
        return invoice_no
    if document_type == "Purchase Order":
        return po_no or order_no
    return invoice_no or po_no or order_no


def calculate_confidence(
    document_type: str,
    type_score: int,
    primary_number: str,
    extracted_date: str,
    customer: str,
    template_name: str = "Unknown",
    number_source: str = "",
    ocr_quality: int = 0,
    has_conflict: bool = False,
) -> int:
    if document_type == "Unknown":
        return 0
    confidence = type_score
    confidence += 30 if (template_name and template_name != "Unknown") else 15
    if primary_number:
        confidence += 25
    if number_source == "OCR+FileName":
        confidence += 15
    elif number_source in {"OCR", "FileName", "Manual"}:
        confidence += 10
    if ocr_quality >= 180:
        confidence += 5
    elif ocr_quality < 40:
        confidence -= 15
    if has_conflict:
        confidence -= 15
    return max(0, min(confidence, 100))
