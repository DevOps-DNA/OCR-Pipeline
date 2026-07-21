"""
Analysis pipeline: staged OCR → classification → file naming → workflow actions.

Combines ocr, rules, and storage into end-to-end document processing.
No Streamlit code lives here.
"""

import re
import shutil
import time
from pathlib import Path

from core.config import OUTPUT_COLUMNS, REVIEW_CONFIDENCE_LIMIT, normalize_processing_settings
from core.ocr import extract_text_with_metadata, ocr_quality_score
from core.rules import (
    calculate_confidence,
    choose_invoice_number,
    choose_order_number,
    choose_primary_number,
    classify_document,
    extract_customer_name,
    extract_date,
    filename_search_text,
    is_suspicious_number,
    normalize_extracted_number,
)
from core.storage import (
    backup_original,
    batch_auto_labelled_dir,
    batch_final_approved_dir,
    batch_review_dir,
    load_cached_analysis,
    save_cached_analysis,
    save_mapping_excel,
    unique_destination_path,
)

# ---------------------------------------------------------------------------
# File naming helpers
# ---------------------------------------------------------------------------

def safe_filename_part(value: str, fallback: str) -> str:
    if not value:
        value = fallback
    value = re.sub(r"[<>:\"/\\|?*]", "_", value)
    value = re.sub(r"[\s\-]+", "_", value)
    value = re.sub(r"_+", "_", value)
    return value.strip("_.")[:60] or fallback


def document_type_code(document_type: str) -> str:
    return {"POD": "POD", "Purchase Invoice": "PI", "Purchase Order": "PO"}.get(document_type, "ReviewRequired")


def build_new_filename(
    document_type: str,
    invoice_no: str,
    order_no: str,
    po_no: str,
    customer: str,
    extension: str,
) -> str:
    type_part = document_type_code(document_type)
    ext = extension.lower()
    if document_type in {"POD", "Purchase Invoice"}:
        return f"{type_part}_{safe_filename_part(invoice_no, 'NoInvoice')}{ext}"
    if document_type == "Purchase Order":
        return f"{type_part}_{safe_filename_part(po_no or order_no, 'NoOrder')}{ext}"
    return f"{type_part}_{safe_filename_part(invoice_no or po_no or order_no, 'NoNumber')}{ext}"


# ---------------------------------------------------------------------------
# Analysis result builder
# ---------------------------------------------------------------------------

def build_analysis_result(
    file_path: Path,
    extracted_text: str,
    ocr_meta: dict,
    settings: dict,
    processing_time: float,
    early_stop_used: bool,
    cache_used: bool,
    include_ocr_text: bool = False,
) -> dict:
    remarks = []
    combined = f"{filename_search_text(file_path.name)}\n{extracted_text}"
    orientation = ocr_meta.get("orientation", "")
    ocr_quality = int(ocr_meta.get("quality", 0) or 0)
    ocr_calls = int(ocr_meta.get("calls", 0) or 0)
    ocr_mode = ocr_meta.get("mode", "")

    invoice_no, invoice_source, invoice_remark = choose_invoice_number(combined, file_path.name)
    if invoice_remark:
        remarks.append(invoice_remark)

    classification = classify_document(combined, file_path.name, invoice_no)
    document_type = classification["document_type"]
    type_score = classification["type_score"]
    remarks.extend(classification["remarks"])

    order_no, order_source = choose_order_number(combined, file_path.name)
    po_no = order_no
    extracted_date = extract_date(combined)
    customer = extract_customer_name(combined) or "UnknownCustomer"
    primary_number = choose_primary_number(document_type, order_no, invoice_no, po_no)
    number_source = order_source if document_type == "Purchase Order" else invoice_source
    has_conflict = any("Classification conflict" in r for r in remarks)

    confidence = calculate_confidence(
        document_type, type_score, primary_number, extracted_date, customer,
        classification["template"], number_source, ocr_quality, has_conflict,
    )

    if not primary_number:
        remarks.append("No primary number found")
    if primary_number and is_suspicious_number(primary_number):
        remarks.append(f"Suspicious primary number: {primary_number}")
        confidence = min(confidence, 40)
    if (document_type == "POD"
            and "receiving confirmation" in classification["pod_indicator"].lower()
            and not invoice_no):
        remarks.append("Weak POD evidence: receiving confirmation found but DN invoice number is missing")
        confidence = min(confidence, 40)
    if ocr_quality < 40 and ocr_mode != "filename":
        remarks.append("OCR quality is low")
    if confidence < REVIEW_CONFIDENCE_LIMIT:
        remarks.append(f"Confidence below {REVIEW_CONFIDENCE_LIMIT}")

    new_filename = ""
    status = "Review Required"
    processable = {"POD", "Purchase Invoice", "Purchase Order"}
    if (document_type in processable
            and primary_number
            and not is_suspicious_number(primary_number)
            and confidence >= REVIEW_CONFIDENCE_LIMIT):
        new_filename = build_new_filename(document_type, invoice_no, order_no, po_no, customer, file_path.suffix)
        status = "Processed"

    result = {
        "Original File Name": file_path.name,
        "New File Name": new_filename,
        "Document Type": document_type,
        "Template Detected": classification["template"],
        "Extracted Invoice No": invoice_no,
        "Extracted Order No": order_no,
        "Extracted PO No": po_no,
        "Extracted Date": extracted_date,
        "Customer/Hospital": customer,
        "Primary Number Used": primary_number,
        "Number Source": number_source,
        "Classification Rule Used": classification["rule"],
        "PO Indicator Found": classification["po_indicator"],
        "POD Indicator Found": classification["pod_indicator"],
        "Invoice Indicator Found": classification["invoice_indicator"],
        "Orientation Used": orientation,
        "OCR Quality Score": ocr_quality,
        "Processing Mode": settings["processing_mode"],
        "OCR Mode Used": ocr_mode,
        "OCR Calls Count": ocr_calls,
        "Processing Time Seconds": round(processing_time, 2),
        "Early Stop Used": "Yes" if early_stop_used else "No",
        "Cache Used": "Yes" if cache_used else "No",
        "Confidence": confidence,
        "Status": status,
        "Remarks": "; ".join(remarks),
        "Batch ID": "",
    }
    if include_ocr_text:
        result["OCR Text"] = extracted_text
    return result


# ---------------------------------------------------------------------------
# Staged OCR escalation logic
# ---------------------------------------------------------------------------

def should_stop_early(result: dict) -> bool:
    if result["Status"] != "Processed":
        return False
    if result["Confidence"] < 85:
        return False
    if "Classification conflict" in result.get("Remarks", ""):
        return False
    return bool(result.get("Primary Number Used"))


def should_run_deep_ocr(result: dict, settings: dict) -> bool:
    if settings["processing_mode"] == "Fast Mode":
        return False
    if settings["processing_mode"] == "Deep Mode":
        return True
    if result["Status"] == "Review Required":
        return True
    if result["Confidence"] < 85:
        return True
    if int(result.get("OCR Quality Score", 0) or 0) < 70:
        return True
    if "Classification conflict" in result.get("Remarks", ""):
        return True
    return False


def filename_only_candidate(file_path: Path, settings: dict, start_time: float) -> dict:
    filename_text = filename_search_text(file_path.name)
    meta = {
        "orientation": "filename",
        "quality": ocr_quality_score(filename_text, file_path.name),
        "calls": 0,
        "mode": "filename",
    }
    return build_analysis_result(file_path, filename_text, meta, settings, time.time() - start_time, True, False)


def filename_candidate_can_skip_ocr(result: dict, settings: dict) -> bool:
    if settings["processing_mode"] == "Deep Mode":
        return False
    if not should_stop_early(result):
        return False
    template = result.get("Template Detected", "")
    if template in {"Sun Pharma Distributor Invoice", "Alembic Supplier Invoice", "Numeric Hospital / Corporate PO"}:
        return True
    if result["Document Type"] == "Purchase Order" and result["Number Source"] in {"FileName", "OCR+FileName"}:
        return True
    return False


# ---------------------------------------------------------------------------
# Main document analysis entry point
# ---------------------------------------------------------------------------

def analyze_document(
    file_path: Path,
    include_ocr_text: bool = False,
    settings=None,
    force_ocr: bool = False,
) -> dict:
    settings = normalize_processing_settings(settings)
    start_time = time.time()

    if not force_ocr:
        cached = load_cached_analysis(file_path, settings)
        if cached:
            result = cached["result"]
            result["Cache Used"] = "Yes"
            if include_ocr_text:
                result["OCR Text"] = cached.get("ocr_text", "")
            return result

    try:
        filename_result = filename_only_candidate(file_path, settings, start_time)
        if filename_candidate_can_skip_ocr(filename_result, settings):
            save_cached_analysis(file_path, settings, filename_result, "")
            if include_ocr_text:
                filename_result["OCR Text"] = ""
            return filename_result

        fast_ocr = extract_text_with_metadata(file_path, settings=settings, deep=False)
        fast_result = build_analysis_result(
            file_path, fast_ocr["text"], fast_ocr, settings,
            time.time() - start_time, should_stop_early(filename_result), False, include_ocr_text,
        )

        if should_stop_early(fast_result) and not should_run_deep_ocr(fast_result, settings):
            fast_result["Early Stop Used"] = "Yes"
            save_cached_analysis(file_path, settings, fast_result, fast_ocr["text"])
            return fast_result

        if should_run_deep_ocr(fast_result, settings):
            deep_ocr = extract_text_with_metadata(file_path, settings=settings, deep=True)
            combined_text = f"{fast_ocr['text']}\n{deep_ocr['text']}"
            deep_meta = {
                "orientation": deep_ocr["orientation"],
                "quality": max(fast_ocr["quality"], deep_ocr["quality"]),
                "calls": fast_ocr["calls"] + deep_ocr["calls"],
                "mode": f"{fast_ocr['mode']}+{deep_ocr['mode']}",
            }
            deep_result = build_analysis_result(
                file_path, combined_text, deep_meta, settings,
                time.time() - start_time, False, False, include_ocr_text,
            )
            save_cached_analysis(file_path, settings, deep_result, combined_text)
            return deep_result

        save_cached_analysis(file_path, settings, fast_result, fast_ocr["text"])
        return fast_result

    except Exception as error:
        result = {col: "" for col in OUTPUT_COLUMNS}
        result.update({
            "Original File Name": file_path.name,
            "Document Type": "Unknown",
            "Template Detected": "Unknown",
            "Classification Rule Used": "OCR failed",
            "OCR Quality Score": 0,
            "Processing Mode": settings["processing_mode"],
            "OCR Calls Count": 0,
            "Processing Time Seconds": round(time.time() - start_time, 2),
            "Early Stop Used": "No",
            "Cache Used": "No",
            "Confidence": 0,
            "Status": "Review Required",
            "Remarks": f"OCR failed: {error}",
            "Batch ID": "",
        })
        if include_ocr_text:
            result["OCR Text"] = ""
        return result


# ---------------------------------------------------------------------------
# Batch file processing
# ---------------------------------------------------------------------------

def process_file(file_path: Path, settings=None, batch_id: str = "") -> dict:
    result = analyze_document(file_path, settings=settings)
    result["Batch ID"] = batch_id

    try:
        backup_original(file_path)
        auto_folder = batch_auto_labelled_dir(batch_id) if batch_id else batch_auto_labelled_dir("")
        review_folder = batch_review_dir(batch_id) if batch_id else batch_review_dir("")
        auto_folder.mkdir(parents=True, exist_ok=True)
        review_folder.mkdir(parents=True, exist_ok=True)

        if result["Status"] == "Processed":
            dest = unique_destination_path(auto_folder, result["New File Name"])
            shutil.move(str(file_path), dest)
            result["New File Name"] = dest.name
            result["Status"] = "Auto Labelled"
        else:
            dest = unique_destination_path(review_folder, file_path.name)
            shutil.move(str(file_path), dest)

    except Exception as error:
        result["Status"] = "Review Required"
        result["Remarks"] = f"{result['Remarks']}; File movement failed: {error}".strip("; ")

    return result


# ---------------------------------------------------------------------------
# Manual review result builder
# ---------------------------------------------------------------------------

def build_manual_result(file_path: Path, document_type: str, document_number: str) -> dict:
    document_number = normalize_extracted_number(document_number)
    invoice_no = document_number if document_type in {"POD", "Purchase Invoice"} else ""
    order_no = document_number if document_type == "Purchase Order" else ""
    po_no = order_no if document_type == "Purchase Order" else ""
    primary_number = choose_primary_number(document_type, order_no, invoice_no, po_no)
    remarks = []

    new_filename = ""
    status = "Review Required"
    if primary_number:
        new_filename = build_new_filename(document_type, invoice_no, order_no, po_no, "", file_path.suffix)
        status = "Manually Processed"
    else:
        remarks.append("Manual correction missing required primary number")

    return {
        "Original File Name": file_path.name,
        "New File Name": new_filename,
        "Document Type": document_type,
        "Template Detected": "Manual",
        "Extracted Invoice No": invoice_no,
        "Extracted Order No": order_no,
        "Extracted PO No": po_no,
        "Extracted Date": "",
        "Customer/Hospital": "",
        "Primary Number Used": primary_number,
        "Number Source": "Manual",
        "Classification Rule Used": "Manual review correction",
        "PO Indicator Found": "",
        "POD Indicator Found": "",
        "Invoice Indicator Found": "",
        "Orientation Used": "",
        "OCR Quality Score": "",
        "Processing Mode": "Manual",
        "OCR Mode Used": "",
        "OCR Calls Count": 0,
        "Processing Time Seconds": 0,
        "Early Stop Used": "",
        "Cache Used": "",
        "Confidence": 100 if primary_number else 0,
        "Status": status,
        "Remarks": "; ".join(remarks),
        "Batch ID": "",
    }


# ---------------------------------------------------------------------------
# Review workflow actions
# ---------------------------------------------------------------------------

def apply_manual_review_correction(
    file_path: Path,
    document_type: str,
    document_number: str,
    batch_id: str = "",
) -> tuple[dict, Path]:
    result = build_manual_result(file_path, document_type, document_number)
    result["Batch ID"] = batch_id
    if result["Status"] != "Manually Processed":
        return result, Path("")
    folder = batch_auto_labelled_dir(batch_id) if batch_id else batch_auto_labelled_dir("")
    folder.mkdir(parents=True, exist_ok=True)
    dest = unique_destination_path(folder, result["New File Name"])
    shutil.move(str(file_path), dest)
    result["New File Name"] = dest.name
    return result, save_mapping_excel([result], batch_id=batch_id)


def approve_current_filename(
    file_path: Path,
    batch_id: str,
    source_label: str,
    analysis: dict | None = None,
    remarks: str = "",
) -> tuple[dict, Path]:
    analysis = analysis or {}
    folder = batch_final_approved_dir(batch_id) if batch_id else batch_final_approved_dir("")
    folder.mkdir(parents=True, exist_ok=True)
    dest = unique_destination_path(folder, file_path.name)
    shutil.move(str(file_path), dest)
    result = {
        "Original File Name": analysis.get("Original File Name", file_path.name),
        "New File Name": dest.name,
        "Document Type": analysis.get("Document Type", ""),
        "Template Detected": analysis.get("Template Detected", "Verification"),
        "Extracted Invoice No": analysis.get("Extracted Invoice No", ""),
        "Extracted Order No": analysis.get("Extracted Order No", ""),
        "Extracted PO No": analysis.get("Extracted PO No", ""),
        "Extracted Date": analysis.get("Extracted Date", ""),
        "Customer/Hospital": analysis.get("Customer/Hospital", ""),
        "Primary Number Used": analysis.get("Primary Number Used", ""),
        "Number Source": "Verified",
        "Classification Rule Used": f"Approved from {source_label}",
        "PO Indicator Found": analysis.get("PO Indicator Found", ""),
        "POD Indicator Found": analysis.get("POD Indicator Found", ""),
        "Invoice Indicator Found": analysis.get("Invoice Indicator Found", ""),
        "Orientation Used": analysis.get("Orientation Used", ""),
        "OCR Quality Score": analysis.get("OCR Quality Score", ""),
        "Processing Mode": "Verification",
        "OCR Mode Used": "",
        "OCR Calls Count": 0,
        "Processing Time Seconds": 0,
        "Early Stop Used": "",
        "Cache Used": "",
        "Confidence": 100,
        "Status": "Approved",
        "Remarks": remarks,
        "Batch ID": batch_id,
    }
    return result, save_mapping_excel([result], batch_id=batch_id)


def edit_and_approve_file(
    file_path: Path,
    document_type: str,
    document_number: str,
    batch_id: str = "",
    source_label: str = "Manual Review",
) -> tuple[dict, Path]:
    result = build_manual_result(file_path, document_type, document_number)
    result["Batch ID"] = batch_id
    if result["Status"] != "Manually Processed":
        return result, Path("")
    folder = batch_final_approved_dir(batch_id) if batch_id else batch_final_approved_dir("")
    folder.mkdir(parents=True, exist_ok=True)
    dest = unique_destination_path(folder, result["New File Name"])
    shutil.move(str(file_path), dest)
    result["New File Name"] = dest.name
    result["Status"] = "Edited & Approved"
    result["Classification Rule Used"] = f"Edit & approve verification from {source_label}"
    return result, save_mapping_excel([result], batch_id=batch_id)


def send_auto_labelled_to_review(file_path: Path, batch_id: str) -> tuple[dict, Path]:
    folder = batch_review_dir(batch_id) if batch_id else batch_review_dir("")
    folder.mkdir(parents=True, exist_ok=True)
    dest = unique_destination_path(folder, file_path.name)
    shutil.move(str(file_path), dest)
    result = {col: "" for col in OUTPUT_COLUMNS}
    result.update({
        "Original File Name": file_path.name,
        "Template Detected": "Verification",
        "Classification Rule Used": "User sent auto-labelled file to review",
        "Processing Mode": "Verification",
        "OCR Calls Count": 0,
        "Processing Time Seconds": 0,
        "Status": "Sent to Review",
        "Remarks": "Auto-labelled file needs manual review",
        "Batch ID": batch_id,
    })
    return result, save_mapping_excel([result], batch_id=batch_id)
