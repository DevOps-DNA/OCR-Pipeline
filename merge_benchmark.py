import csv
import sys
from pathlib import Path

output_dir = Path(r"E:\DN Associates\Mock Run for Benchmarking\my-python-app\benchmark_outputs")

def read_csv(path):
    with path.open("r", encoding="utf-8") as f:
        return list(csv.DictReader(f))

def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

def build_summary(rows, engine_name, dataset_dir):
    total = len(rows)
    predicted = sum(1 for r in rows if r["Benchmark Outcome"] == "Predicted")
    abstained = total - predicted
    by_type = {}
    for r in rows:
        label = r.get("Document Type", "Unknown")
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

# Collect all paddleocr batch files
paddle_files = sorted(output_dir.glob("paddleocr_detailed_results*.csv"))
# Exclude the single-file test
paddle_files = [f for f in paddle_files if "_0026_0026" not in f.name]

all_paddle = []
seen_indices = set()
for pf in paddle_files:
    for row in read_csv(pf):
        idx = int(row.get("Dataset Index", 0))
        if idx and idx not in seen_indices:
            seen_indices.add(idx)
            all_paddle.append(row)
        elif idx in seen_indices:
            pass  # skip duplicate

all_paddle.sort(key=lambda r: int(r.get("Dataset Index", 0)))

# Also get textract results (single file)
textract_file = output_dir / "textract_detailed_results.csv"
all_textract = read_csv(textract_file)
all_textract.sort(key=lambda r: int(r.get("Dataset Index", 0)))

# Write merged paddleocr results
merged_paddle = output_dir / "paddleocr_detailed_results_merged.csv"
write_csv(merged_paddle, all_paddle)
print(f"PaddleOCR merged: {len(all_paddle)} records")

# Write paddleocr summary
merged_ps = output_dir / "paddleocr_summary_merged.csv"
write_csv(merged_ps, build_summary(all_paddle, "paddleocr", "Merged"))
for row in build_summary(all_paddle, "paddleocr", "Merged"):
    print(f"  {row['metric']}: {row['value']}")

# Write textract merged (same as original)
merged_textract = output_dir / "textract_detailed_results_merged.csv"
write_csv(merged_textract, all_textract)
print(f"\nTextract: {len(all_textract)} records")
for row in build_summary(all_textract, "textract", "Merged"):
    print(f"  {row['metric']}: {row['value']}")

# Compare: build lookup
paddle_by_idx = {int(r["Dataset Index"]): r for r in all_paddle}
textract_by_idx = {int(r["Dataset Index"]): r for r in all_textract}

all_indices = sorted(set(list(paddle_by_idx.keys()) + list(textract_by_idx.keys())))
comparison = []
for idx in all_indices:
    p = paddle_by_idx.get(idx, {})
    t = textract_by_idx.get(idx, {})
    p_outcome = p.get("Benchmark Outcome", "N/A")
    t_outcome = t.get("Benchmark Outcome", "N/A")
    p_dtype = p.get("Document Type", "N/A")
    t_dtype = t.get("Document Type", "N/A")
    comparison.append({
        "Dataset Index": idx,
        "Filename": t.get("Original File Name", p.get("Original File Name", "")),
        "Textract Outcome": t_outcome,
        "Textract Doc Type": t_dtype,
        "PaddleOCR Outcome": p_outcome,
        "PaddleOCR Doc Type": p_dtype,
        "Match?": "Yes" if p_outcome == t_outcome and p_dtype == t_dtype else "No",
        "Both Predicted?": "Yes" if p_outcome == "Predicted" and t_outcome == "Predicted" else "No",
    })

comp_file = output_dir / "textract_vs_paddleocr_comparison.csv"
write_csv(comp_file, comparison)

# Stats
both_pred = sum(1 for r in comparison if r["Both Predicted?"] == "Yes")
both_abs = sum(1 for r in comparison if r["Match?"] == "Yes" and r["Textract Outcome"] == "Abstained")
mismatch = sum(1 for r in comparison if r["Match?"] == "No")
print(f"\n--- Comparison ---")
print(f"Total: {len(comparison)}")
print(f"Both Predicted (agreed): {both_pred}")
print(f"Both Abstained (agreed): {both_abs}")
print(f"Mismatched: {mismatch}")
print(f"Saved to {comp_file}")
