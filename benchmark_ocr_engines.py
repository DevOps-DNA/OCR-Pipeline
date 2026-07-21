import argparse
import csv
import os
import time
from pathlib import Path

import app


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".pdf"}


def find_supported_files(dataset_dir: Path) -> list[Path]:
    files = []
    for path in sorted(dataset_dir.iterdir()):
        if not path.is_file():
            continue
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        if path.stat().st_size <= 0:
            continue
        files.append(path)
    return files


def run_textract(file_path: Path) -> tuple[str, dict]:
    import textract

    started = time.time()
    text = textract.process(str(file_path), method="tesseract", encoding="utf-8").decode("utf-8", errors="ignore")
    return text, {
        "orientation": "textract",
        "quality": app.ocr_quality_score(text, file_path.name),
        "calls": 1,
        "mode": "textract",
        "engine_time_seconds": round(time.time() - started, 2),
    }


def run_paddle(file_path: Path, paddle_ocr) -> tuple[str, dict]:
    started = time.time()
    prediction = paddle_ocr.ocr(str(file_path), cls=False)
    text_chunks = []
    pages = prediction if isinstance(prediction, list) else [prediction]

    for page in pages:
        if not isinstance(page, list):
            continue
        for line in page:
            if not isinstance(line, list) or len(line) < 2:
                continue
            recognition = line[1]
            if isinstance(recognition, tuple) and recognition:
                text_chunks.append(str(recognition[0]))

    text = "\n".join(text_chunks)
    return text, {
        "orientation": "paddleocr",
        "quality": app.ocr_quality_score(text, file_path.name),
        "calls": 1,
        "mode": "paddleocr",
        "engine_time_seconds": round(time.time() - started, 2),
    }


def load_paddle():
    os.environ.setdefault("FLAGS_use_mkldnn", "0")
    from paddleocr import PaddleOCR

    return PaddleOCR(
        use_angle_cls=False,
        lang="en",
        show_log=False,
        det_limit_side_len=960,
        rec_batch_num=1,
        cpu_threads=1,
    )


def analyze_with_engine(file_path: Path, engine_name: str, paddle_ocr=None) -> dict:
    settings = app.normalize_processing_settings(
        {
            "processing_mode": "Balanced Mode",
            "pdf_page_limit": 1,
            "deep_scan_all_pdf_pages": False,
            "enable_threshold_ocr": False,
            "enable_rotation_ocr": True,
        }
    )
    started = time.time()

    if engine_name == "textract":
        extracted_text, meta = run_textract(file_path)
    elif engine_name == "paddleocr":
        extracted_text, meta = run_paddle(file_path, paddle_ocr)
    else:
        raise ValueError(f"Unsupported engine: {engine_name}")

    result = app.build_analysis_result(
        file_path=file_path,
        extracted_text=extracted_text,
        ocr_meta=meta,
        settings=settings,
        processing_time=time.time() - started,
        early_stop_used=False,
        cache_used=False,
        include_ocr_text=False,
    )
    result["OCR Engine"] = engine_name
    result["Engine OCR Seconds"] = meta["engine_time_seconds"]
    result["Benchmark Outcome"] = "Predicted" if result.get("Status") == "Processed" else "Abstained"
    return result


def build_summary(rows: list[dict], engine_name: str, dataset_dir: Path) -> list[dict]:
    total = len(rows)
    predicted = sum(1 for row in rows if row["Benchmark Outcome"] == "Predicted")
    abstained = total - predicted
    by_type = {}
    for row in rows:
        label = row.get("Document Type", "Unknown")
        by_type[label] = by_type.get(label, 0) + 1

    summary = [
        {"metric": "engine", "value": engine_name},
        {"metric": "dataset_dir", "value": str(dataset_dir)},
        {"metric": "total_files", "value": total},
        {"metric": "predicted", "value": predicted},
        {"metric": "abstained", "value": abstained},
        {"metric": "prediction_rate", "value": round((predicted / total) * 100, 2) if total else 0},
        {"metric": "abstention_rate", "value": round((abstained / total) * 100, 2) if total else 0},
    ]
    for label, count in sorted(by_type.items()):
        summary.append({"metric": f"document_type::{label}", "value": count})
    return summary


def write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if not rows:
        return
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark OCR engines using the app's rule engine.")
    parser.add_argument("--dataset", required=True, help="Path to the image dataset directory.")
    parser.add_argument("--engine", choices=["textract", "paddleocr"], required=True)
    parser.add_argument("--output-dir", required=True, help="Directory where CSV outputs will be saved.")
    parser.add_argument("--start", type=int, default=1, help="1-indexed file number to start from (default 1).")
    parser.add_argument("--limit", type=int, default=0, help="Maximum number of files to process in this batch (0 = all remaining).")
    parser.add_argument("--restart-every", type=int, default=0, help="Restart PaddleOCR engine every N files to prevent memory leaks (0 = never).")
    args = parser.parse_args()

    dataset_dir = Path(args.dataset)
    output_dir = Path(args.output_dir)
    files = find_supported_files(dataset_dir)
    if not files:
        raise SystemExit(f"No supported files found in {dataset_dir}")

    start_idx = args.start - 1
    if start_idx > 0:
        files = files[start_idx:]
    if args.limit and args.limit > 0:
        files = files[: args.limit]

    def get_paddle():
        return load_paddle() if args.engine == "paddleocr" else None

    paddle_ocr = get_paddle()
    rows = []
    files_since_restart = 0

    end_idx = args.start + len(files) - 1
    batch_count = len(files)
    detail_path = output_dir / f"{args.engine}_detailed_results_{args.start:04d}_{end_idx:04d}.csv"
    summary_path = output_dir / f"{args.engine}_summary_{args.start:04d}_{end_idx:04d}.csv"
    for batch_offset, file_path in enumerate(files, start=1):
        dataset_index = args.start + batch_offset - 1
        try:
            result = analyze_with_engine(file_path, args.engine, paddle_ocr=paddle_ocr)
            result["Dataset Index"] = dataset_index
            rows.append(result)
            print(f"[{dataset_index}/{end_idx}] batch[{batch_offset}/{batch_count}] {args.engine}: {file_path.name} -> {result['Benchmark Outcome']} ({result['Document Type']})")
        except Exception as error:
            rows.append(
                {
                    "Original File Name": file_path.name,
                    "New File Name": "",
                    "Document Type": "Unknown",
                    "Template Detected": "Unknown",
                    "Extracted Invoice No": "",
                    "Extracted Order No": "",
                    "Extracted PO No": "",
                    "Extracted Date": "",
                    "Customer/Hospital": "",
                    "Primary Number Used": "",
                    "Number Source": "",
                    "Classification Rule Used": "Benchmark OCR failed",
                    "PO Indicator Found": "",
                    "POD Indicator Found": "",
                    "Invoice Indicator Found": "",
                    "Orientation Used": "",
                    "OCR Quality Score": 0,
                    "Processing Mode": "Balanced Mode",
                    "OCR Mode Used": args.engine,
                    "OCR Calls Count": 0,
                    "Processing Time Seconds": 0,
                    "Early Stop Used": "No",
                    "Cache Used": "No",
                    "Confidence": 0,
                    "Status": "Review Required",
                    "Remarks": str(error),
                    "Batch ID": "",
                    "OCR Engine": args.engine,
                    "Engine OCR Seconds": 0,
                    "Benchmark Outcome": "Abstained",
                    "Dataset Index": dataset_index,
                }
            )
            print(f"[{dataset_index}/{end_idx}] batch[{batch_offset}/{batch_count}] {args.engine}: {file_path.name} -> ERROR {error}")

        files_since_restart += 1
        if args.restart_every > 0 and files_since_restart >= args.restart_every and batch_offset < batch_count:
            if args.engine == "paddleocr":
                del paddle_ocr
                paddle_ocr = get_paddle()
                files_since_restart = 0
                print(f"[engine-restart] PaddleOCR reinitialized after {args.restart_every} files")

        if batch_offset % 5 == 0 or batch_offset == batch_count:
            write_csv(detail_path, rows)
            write_csv(summary_path, build_summary(rows, args.engine, dataset_dir))

    write_csv(detail_path, rows)
    write_csv(summary_path, build_summary(rows, args.engine, dataset_dir))
    print(f"Saved details to {detail_path}")
    print(f"Saved summary to {summary_path}")


if __name__ == "__main__":
    main()
