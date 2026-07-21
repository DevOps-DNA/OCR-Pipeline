"""
Streamlit front-end for the DN Associates Document Auto-Labelling tool.

All business logic lives in the core/ package:
  core.config    — paths and constants
  core.storage   — file/batch/cache/Excel I/O
  core.ocr       — image preprocessing and Tesseract calls
  core.rules     — document patterns, classification, field extraction
  core.pipeline  — end-to-end analysis and review workflow
"""

import time
from pathlib import Path

import pandas as pd
import streamlit as st

from core.config import APP_ROOT, DEFAULT_INPUT_DIR, normalize_processing_settings
from core.ocr import get_pdf_page_count, load_preview_image
from core.pipeline import (
    analyze_document,
    approve_current_filename,
    build_new_filename,
    edit_and_approve_file,
    filename_only_candidate,
    process_file,
    send_auto_labelled_to_review,
)
from core.storage import (
    batch_auto_labelled_dir,
    batch_final_approved_dir,
    batch_mapping_path,
    batch_review_dir,
    check_ocr_setup,
    clear_folder_files,
    count_excel_files,
    count_supported_files,
    create_batch_id,
    ensure_batch_folders,
    ensure_project_folders,
    find_mapping_analysis,
    find_supported_files,
    list_batch_ids,
    load_cached_analysis,
    make_zip_download,
    save_mapping_excel,
    save_uploaded_files,
)

SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf"}
CACHE_DIR = APP_ROOT / "06_OCR_Cache"
BACKUP_DIR = APP_ROOT / "05_Backup_Originals"


# ---------------------------------------------------------------------------
# Preview widget
# ---------------------------------------------------------------------------

def render_document_preview(file_path: Path, key_prefix: str) -> None:
    active_key = f"{key_prefix}_active_file"
    if st.session_state.get(active_key) != str(file_path):
        st.session_state[active_key] = str(file_path)
        st.session_state[f"{key_prefix}_rotation"] = 0
        st.session_state[f"{key_prefix}_zoom"] = 1.0
        st.session_state[f"{key_prefix}_page"] = 1

    rotation_key = f"{key_prefix}_rotation"
    zoom_key = f"{key_prefix}_zoom"
    page_key = f"{key_prefix}_page"
    page_count = get_pdf_page_count(file_path) if file_path.suffix.lower() == ".pdf" else 1
    st.session_state[page_key] = max(1, min(int(st.session_state.get(page_key, 1)), page_count))

    cols = st.columns(7)
    if cols[0].button("Rotate left", key=f"{key_prefix}_rotate_left"):
        st.session_state[rotation_key] = (int(st.session_state.get(rotation_key, 0)) + 90) % 360
    if cols[1].button("Rotate right", key=f"{key_prefix}_rotate_right"):
        st.session_state[rotation_key] = (int(st.session_state.get(rotation_key, 0)) - 90) % 360
    if cols[2].button("Zoom in", key=f"{key_prefix}_zoom_in"):
        st.session_state[zoom_key] = min(float(st.session_state.get(zoom_key, 1.0)) + 0.25, 3.0)
    if cols[3].button("Zoom out", key=f"{key_prefix}_zoom_out"):
        st.session_state[zoom_key] = max(float(st.session_state.get(zoom_key, 1.0)) - 0.25, 0.5)
    if cols[4].button("Reset view", key=f"{key_prefix}_reset_view"):
        st.session_state[rotation_key] = 0
        st.session_state[zoom_key] = 1.0
        st.session_state[page_key] = 1
    if cols[5].button("Previous page", key=f"{key_prefix}_previous_page",
                       disabled=page_count <= 1 or st.session_state[page_key] <= 1):
        st.session_state[page_key] -= 1
    if cols[6].button("Next page", key=f"{key_prefix}_next_page",
                       disabled=page_count <= 1 or st.session_state[page_key] >= page_count):
        st.session_state[page_key] += 1

    preview = load_preview_image(file_path, st.session_state[page_key])
    if preview is None:
        st.warning("Preview is not available for this file.")
        return

    rotation = int(st.session_state.get(rotation_key, 0))
    zoom = float(st.session_state.get(zoom_key, 1.0))
    if rotation:
        preview = preview.rotate(rotation, expand=True)
    if zoom != 1.0:
        w, h = preview.size
        preview = preview.resize((max(1, int(w * zoom)), max(1, int(h * zoom))))

    caption = file_path.name
    if page_count > 1:
        caption = f"{file_path.name} - page {st.session_state[page_key]} of {page_count}"
    st.image(preview, caption=caption, use_container_width=True)


# ---------------------------------------------------------------------------
# Batch download widget
# ---------------------------------------------------------------------------

def render_batch_downloads(batch_id: str) -> None:
    if not batch_id:
        st.info("Process a batch first to enable downloads.")
        return

    mapping_path = batch_mapping_path(batch_id)
    auto_files = find_supported_files(batch_auto_labelled_dir(batch_id))
    review_files = find_supported_files(batch_review_dir(batch_id))
    final_files = find_supported_files(batch_final_approved_dir(batch_id))

    st.caption(f"Downloads for {batch_id}")
    c1, c2, c3, c4 = st.columns(4)

    with c1:
        if mapping_path.exists():
            st.download_button("Download Excel Mapping", data=mapping_path.read_bytes(),
                               file_name=mapping_path.name,
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                               key=f"dl_excel_{batch_id}")
        else:
            st.button("Download Excel Mapping", disabled=True, key=f"dl_excel_disabled_{batch_id}")

    with c2:
        if auto_files:
            st.download_button(f"Download Auto Labelled ({len(auto_files)})",
                               data=make_zip_download(auto_files),
                               file_name=f"{batch_id}_auto_labelled_files.zip",
                               mime="application/zip", key=f"dl_auto_{batch_id}")
        else:
            st.button("Download Auto Labelled (0)", disabled=True, key=f"dl_auto_disabled_{batch_id}")

    with c3:
        if review_files:
            st.download_button(f"Download Review Files ({len(review_files)})",
                               data=make_zip_download(review_files),
                               file_name=f"{batch_id}_review_required_files.zip",
                               mime="application/zip", key=f"dl_review_{batch_id}")
        else:
            st.button("Download Review Files (0)", disabled=True, key=f"dl_review_disabled_{batch_id}")

    with c4:
        if final_files:
            st.download_button(f"Download Final Approved ({len(final_files)})",
                               data=make_zip_download(final_files),
                               file_name=f"{batch_id}_final_approved_files.zip",
                               mime="application/zip", key=f"dl_final_{batch_id}")
        else:
            st.button("Download Final Approved (0)", disabled=True, key=f"dl_final_disabled_{batch_id}")


# ---------------------------------------------------------------------------
# Main Streamlit app
# ---------------------------------------------------------------------------

def main() -> None:
    st.set_page_config(page_title="Document Auto-Labelling MVP", layout="wide")
    ensure_project_folders()
    if "current_batch_id" not in st.session_state:
        st.session_state["current_batch_id"] = ""

    st.title("Document Auto-Labelling MVP")
    st.write("Rule-based OCR labelling for Purchase Invoices, POD documents, and Purchase Orders.")

    # ----- Sidebar -------------------------------------------------------
    with st.sidebar:
        st.header("Folders")
        st.caption(f"Project folder: {APP_ROOT}")
        st.caption("On Streamlit Cloud, use the upload box in the main page.")
        input_folder_text = st.text_input(
            "Advanced: input folder path",
            value=str(DEFAULT_INPUT_DIR),
            help="For local desktop use, place files in this folder before processing.",
        )
        st.info("Original files are copied to backup before the app moves them.")

        st.header("Batch")
        current_sidebar_batch = st.session_state.get("current_batch_id", "")
        st.caption(f"Current batch: {current_sidebar_batch or 'No batch processed yet'}")
        if st.button("Start New Batch"):
            st.session_state["current_batch_id"] = create_batch_id()
            ensure_batch_folders(st.session_state["current_batch_id"])
            st.rerun()

        st.header("Reset")
        if st.button("Clear Input Queue"):
            removed = clear_folder_files(DEFAULT_INPUT_DIR, SUPPORTED_EXTENSIONS)
            st.session_state["last_uploaded_signature"] = ()
            st.success(f"Cleared {removed} input file(s).")
        if st.button("Clear Current Batch Review Files", disabled=not current_sidebar_batch):
            removed = clear_folder_files(batch_review_dir(current_sidebar_batch), SUPPORTED_EXTENSIONS)
            st.success(f"Cleared {removed} review file(s) from {current_sidebar_batch}.")
        if st.button("Clear OCR Cache"):
            removed = clear_folder_files(CACHE_DIR, {".json"})
            st.success(f"Cleared {removed} OCR cache file(s).")
        confirm_delete = st.checkbox("I understand this will delete backup files.")
        if st.button("Clear Backup Originals", disabled=not confirm_delete):
            removed = clear_folder_files(BACKUP_DIR)
            st.success(f"Cleared {removed} backup file(s).")

        st.header("Performance")
        processing_mode = st.selectbox(
            "Processing Mode",
            options=["Fast Mode", "Balanced Mode", "Deep Mode"],
            index=1,
            help="Fast avoids deep OCR. Balanced escalates only when needed. Deep is slowest.",
        )
        pdf_page_limit = st.selectbox("PDF Page Limit", options=["1", "2", "3", "All"], index=0)
        deep_scan_all_pdf_pages = st.checkbox("Deep scan all PDF pages", value=False)
        enable_threshold_ocr = st.checkbox("Enable threshold OCR", value=False)
        default_rotation = processing_mode in {"Balanced Mode", "Deep Mode"}
        enable_rotation_ocr = st.checkbox("Enable rotation OCR when needed", value=default_rotation)

    processing_settings = normalize_processing_settings({
        "processing_mode": processing_mode,
        "pdf_page_limit": pdf_page_limit,
        "deep_scan_all_pdf_pages": deep_scan_all_pdf_pages,
        "enable_threshold_ocr": enable_threshold_ocr,
        "enable_rotation_ocr": enable_rotation_ocr,
    })

    input_dir = Path(input_folder_text).expanduser()
    current_batch_id = st.session_state.get("current_batch_id", "")

    # ----- Upload --------------------------------------------------------
    st.subheader("Upload Documents")
    st.caption("For the online app, upload files here.")
    upload_mode = st.radio("Upload mode",
                           options=["Individual files", "Combined scan PDF coming soon"],
                           horizontal=True)
    if upload_mode == "Combined scan PDF coming soon":
        st.info("Combined scan PDF splitting is planned.")
    uploaded_files = st.file_uploader(
        "Upload JPG, JPEG, PNG, or PDF files",
        type=["jpg", "jpeg", "png", "pdf"],
        accept_multiple_files=True,
        disabled=upload_mode == "Combined scan PDF coming soon",
    )

    sig = tuple((f.name, f.size) for f in uploaded_files or [])
    if "last_uploaded_signature" not in st.session_state:
        st.session_state["last_uploaded_signature"] = ()
    if uploaded_files and sig != st.session_state["last_uploaded_signature"]:
        saved = save_uploaded_files(uploaded_files)
        st.session_state["last_uploaded_signature"] = sig
        if saved:
            st.success(f"Added {len(saved)} uploaded file(s) to the processing queue.")
        else:
            st.warning("No supported files were added.")

    # ----- Metrics -------------------------------------------------------
    files = find_supported_files(input_dir)
    ocr_ready, missing_tools = check_ocr_setup(files)
    auto_count = count_supported_files(batch_auto_labelled_dir(current_batch_id)) if current_batch_id else 0
    review_count = count_supported_files(batch_review_dir(current_batch_id)) if current_batch_id else 0
    final_count = count_supported_files(batch_final_approved_dir(current_batch_id)) if current_batch_id else 0
    excel_count = count_excel_files(APP_ROOT / "04_Output_Excel")

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Files found", len(files))
    c2.metric("Auto Labelled", auto_count)
    c3.metric("Review folder", review_count)
    c4.metric("Final Approved", final_count)
    c5.metric("Excel folder", excel_count)

    # ----- File list and processing --------------------------------------
    st.subheader("Files Ready for Processing")
    if files:
        st.dataframe(pd.DataFrame({"File Name": [f.name for f in files]}),
                     use_container_width=True, hide_index=True)
    else:
        st.warning("No supported files found in the selected input folder.")

    if missing_tools:
        st.error("OCR setup is incomplete. Install the missing tools before processing.")
        for tool in missing_tools:
            st.write(f"- {tool}")
        st.caption("See README.md for Windows installation steps. macOS: brew install tesseract poppler")

    if st.button("Process Documents", type="primary", disabled=not files or not ocr_ready):
        batch_id = create_batch_id()
        st.session_state["current_batch_id"] = batch_id
        ensure_batch_folders(batch_id)
        results = []
        progress_bar = st.progress(0)
        status_text = st.empty()

        for idx, fp in enumerate(files, start=1):
            status_text.write(f"Processing {fp.name} ({idx} of {len(files)})")
            results.append(process_file(fp, settings=processing_settings, batch_id=batch_id))
            progress_bar.progress(idx / len(files))

        output_excel = save_mapping_excel(results, batch_id=batch_id)
        st.success(f"Processing complete for {batch_id}. Excel: {output_excel.name}")
        st.subheader("Processing Results")
        st.dataframe(pd.DataFrame(results), use_container_width=True, hide_index=True)

        with open(output_excel, "rb") as ef:
            st.download_button("Download Excel Mapping", data=ef,
                               file_name=output_excel.name,
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

        auto_downloads = [
            batch_auto_labelled_dir(batch_id) / r["New File Name"]
            for r in results if r.get("Status") == "Auto Labelled" and r.get("New File Name")
        ]
        review_downloads = [
            batch_review_dir(batch_id) / r["Original File Name"]
            for r in results if r.get("Status") == "Review Required" and r.get("Original File Name")
        ]
        if auto_downloads:
            st.download_button("Download Auto Labelled Files", data=make_zip_download(auto_downloads),
                               file_name="auto_labelled_files.zip", mime="application/zip")
        if review_downloads:
            st.download_button("Download Review Required Files", data=make_zip_download(review_downloads),
                               file_name="review_required_files.zip", mime="application/zip")

    # ----- Downloads section --------------------------------------------
    current_batch_id = st.session_state.get("current_batch_id", "")
    st.divider()
    st.subheader("Downloads")
    download_batches = list_batch_ids()
    if current_batch_id and current_batch_id not in download_batches:
        download_batches.insert(0, current_batch_id)

    if download_batches:
        default_idx = download_batches.index(current_batch_id) if current_batch_id in download_batches else 0
        selected_dl_batch = st.selectbox("Download batch", options=download_batches, index=default_idx,
                                         help="Current batch is selected by default.")
        render_batch_downloads(selected_dl_batch)
    else:
        render_batch_downloads("")

    # ----- Review & Verification ----------------------------------------
    st.divider()
    st.subheader("Review & Verification")

    known_batches = list_batch_ids()
    if current_batch_id and current_batch_id not in known_batches:
        known_batches.insert(0, current_batch_id)
    if not known_batches:
        st.info("No review batches are available yet.")
        return

    top_col1, top_col2 = st.columns(2)
    with top_col1:
        default_batch_idx = known_batches.index(current_batch_id) if current_batch_id in known_batches else 0
        selected_review_batch = st.selectbox("Review batch", options=known_batches, index=default_batch_idx)
    with top_col2:
        review_source = st.radio("Review queue", options=["Auto Labelled", "Review Required"],
                                 horizontal=True)

    review_dir = (batch_auto_labelled_dir(selected_review_batch)
                  if review_source == "Auto Labelled"
                  else batch_review_dir(selected_review_batch))
    review_files = find_supported_files(review_dir)
    if not review_files:
        st.info(f"No files are waiting in {review_source} for {selected_review_batch}.")
        return

    selected_name = st.selectbox("Review file", options=[fp.name for fp in review_files])
    selected_file = review_dir / selected_name

    mapped = find_mapping_analysis(selected_review_batch, selected_file, review_source)
    cached = load_cached_analysis(selected_file, processing_settings)
    if mapped:
        review_analysis = mapped
        review_analysis["OCR Text"] = cached.get("ocr_text", "") if cached else ""
    elif cached:
        review_analysis = cached["result"]
        review_analysis["Cache Used"] = "Yes"
        review_analysis["OCR Text"] = cached.get("ocr_text", "")
    else:
        review_analysis = filename_only_candidate(selected_file, processing_settings, time.time())
        review_analysis["OCR Text"] = ""
        review_analysis["Remarks"] = (
            review_analysis.get("Remarks", "")
            + "; Loaded filename-only suggestion. Use Re-run OCR if needed."
        ).strip("; ")

    doc_type_options = ["POD", "Purchase Invoice", "Purchase Order"]
    suggested_type = review_analysis.get("Document Type", "POD")
    suggested_idx = doc_type_options.index(suggested_type) if suggested_type in doc_type_options else 0
    suggested_number = (
        review_analysis.get("Primary Number Used", "")
        or review_analysis.get("Extracted Invoice No", "")
        or review_analysis.get("Extracted PO No", "")
        or review_analysis.get("Extracted Order No", "")
    )

    left_col, right_col = st.columns([1.15, 0.85])
    with left_col:
        st.write("Document preview")
        render_document_preview(selected_file,
                                f"preview_{selected_review_batch}_{review_source.replace(' ', '_')}")

    with right_col:
        st.write("Correction form")
        st.dataframe(pd.DataFrame([{
            "Template": review_analysis.get("Template Detected", ""),
            "Suggested Type": review_analysis.get("Document Type", ""),
            "Suggested Number": suggested_number,
            "Confidence": review_analysis.get("Confidence", ""),
            "Status": review_analysis.get("Status", ""),
        }]), use_container_width=True, hide_index=True)

        if review_analysis.get("Remarks", ""):
            st.warning(str(review_analysis["Remarks"]))

        manual_type = st.selectbox("Correct document type", options=doc_type_options, index=suggested_idx)
        manual_number = st.text_input("Document number", value=suggested_number)

        preview_invoice = manual_number if manual_type in {"POD", "Purchase Invoice"} else ""
        preview_order = manual_number if manual_type == "Purchase Order" else ""
        preview_name = build_new_filename(manual_type, preview_invoice, preview_order, preview_order, "", selected_file.suffix)
        st.caption(f"Approved file name preview: {preview_name}")

        action_col1, action_col2 = st.columns(2)
        with action_col1:
            if st.button("Approve", type="primary", disabled=review_source != "Auto Labelled"):
                result, excel = approve_current_filename(
                    selected_file, selected_review_batch, review_source,
                    analysis=review_analysis, remarks="Auto-labelled file approved without edit",
                )
                st.success(f"Approved: {result['New File Name']}")
                st.write(f"Excel mapping updated: {excel.name}")

        with action_col2:
            if st.button("Edit & Approve"):
                result, excel = edit_and_approve_file(
                    selected_file, manual_type, manual_number,
                    batch_id=selected_review_batch, source_label=review_source,
                )
                if result["Status"] == "Edited & Approved":
                    st.success(f"Approved with edits: {result['New File Name']}")
                    st.write(f"Excel mapping updated: {excel.name}")
                else:
                    st.error(result["Remarks"] or "Edited approval could not be applied.")

        if st.button("Send to Review", disabled=review_source != "Auto Labelled"):
            result, excel = send_auto_labelled_to_review(selected_file, selected_review_batch)
            st.warning(f"Moved to Review Required: {result['Original File Name']}")
            st.write(f"Excel mapping updated: {excel.name}")

        with st.expander("Advanced / Debug"):
            if st.button("Re-run OCR for this file"):
                with st.spinner("Re-running OCR..."):
                    review_analysis = analyze_document(
                        selected_file, include_ocr_text=True,
                        settings=processing_settings, force_ocr=True,
                    )
            st.text_area("OCR text", value=review_analysis.get("OCR Text", ""), height=220)


if __name__ == "__main__":
    main()
