"""
Generate an interactive HTML review page from any benchmark CSV.

Auto-detects columns — works with both Tesseract (benchmark_results.csv)
and PaddleOCR (paddle_results.csv) outputs.

Shows each predicted document's image alongside extracted fields.
Reviewer marks each row correct / incorrect / uncertain, adds notes,
then exports a ground-truth CSV with one click.

Usage:
    python generate_review.py
    python generate_review.py --csv paddle_results.csv --out paddle_review.html
    python generate_review.py --csv benchmark_results.csv --dataset "E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD"
"""

import argparse
import base64
import csv
import html as html_mod
import sys
from pathlib import Path

DEFAULT_CSV = Path(__file__).parent / "benchmark_results.csv"
DEFAULT_DATASET = Path("E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD")
DEFAULT_OUT = Path(__file__).parent / "review_report.html"

# Fields to always hide from the review card (boring metadata)
HIDE_FIELDS = {"predicted", "elapsed_s", "reason", "file"}

# Fields to show with emphasis (bold, large)
HIGHLIGHT_FIELDS = {"invoice_no", "order_no"}


def image_to_data_uri(img_path: Path, max_width: int = 900) -> str:
    """Read image, resize for review, return base64 data URI."""
    try:
        from PIL import Image
        import io
        img = Image.open(img_path)
        w, h = img.size
        if w > max_width:
            scale = max_width / w
            img = img.resize((max_width, int(h * scale)), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=75)
        b64 = base64.b64encode(buf.getvalue()).decode()
        return f"data:image/jpeg;base64,{b64}"
    except Exception:
        return ""


def pretty_label(key: str) -> str:
    """invoice_no → Invoice No, ocr_quality → OCR Quality, etc."""
    return key.replace("_", " ").title().replace("Ocr", "OCR").replace("No", "No")


def generate_html(csv_path: Path, dataset_dir: Path, out_path: Path):
    rows = []
    fieldnames = []
    with open(csv_path, encoding="utf-8") as f:
        reader = csv.DictReader(f)
        fieldnames = reader.fieldnames or []
        for r in reader:
            if r.get("predicted", "").strip().lower() == "true":
                rows.append(r)

    if not rows:
        print("No predicted rows found in CSV.")
        sys.exit(1)

    # Detect which useful fields exist
    display_fields = [f for f in fieldnames if f not in HIDE_FIELDS]
    has_invoice = "invoice_no" in fieldnames
    has_source = "source" in fieldnames

    engine_label = "PaddleOCR" if has_source and "customer" not in fieldnames else "Tesseract"

    print(f"Building review for {len(rows)} predicted files ({engine_label} mode)...")

    # Build card HTML for each row
    cards = []
    for idx, row in enumerate(rows):
        fname = row["file"]
        img_path = dataset_dir / fname
        data_uri = image_to_data_uri(img_path)

        img_tag = (
            f'<img src="{data_uri}" class="doc-img" onclick="toggleZoom(this)">'
            if data_uri
            else f'<div class="no-img">Image not found: {fname}</div>'
        )

        # Build field rows dynamically
        field_rows_html = ""
        for field in display_fields:
            val = html_mod.escape(row.get(field, "") or "")
            label = pretty_label(field)
            css = ' class="extracted-val"' if field in HIGHLIGHT_FIELDS else ""
            field_rows_html += f"<tr><th>{label}</th><td{css}>{val}</td></tr>\n"

        cards.append(f"""
        <div class="card" id="card-{idx}">
            <div class="card-header">
                <span class="file-num">#{idx+1}</span>
                <span class="file-name">{html_mod.escape(fname)}</span>
                <span class="verdict-badge" id="badge-{idx}">Pending</span>
            </div>
            <div class="card-body">
                <div class="img-panel">
                    {img_tag}
                </div>
                <div class="fields-panel">
                    <table class="fields-table">
                        {field_rows_html}
                    </table>

                    <div class="review-section">
                        <div class="verdict-row">
                            <label class="verdict-label">Verdict:</label>
                            <button class="btn btn-correct" onclick="setVerdict({idx}, 'correct')">Correct</button>
                            <button class="btn btn-wrong" onclick="setVerdict({idx}, 'wrong')">Wrong</button>
                            <button class="btn btn-partial" onclick="setVerdict({idx}, 'partial')">Partial</button>
                        </div>
                        <div class="corrections-row">
                            <label>Correct Invoice No:</label>
                            <input type="text" id="corr-inv-{idx}" placeholder="Leave blank if extraction is right" value="">
                        </div>
                        <div class="notes-row">
                            <label>Notes:</label>
                            <input type="text" id="notes-{idx}" placeholder="Optional reviewer notes" value="">
                        </div>
                    </div>
                </div>
            </div>
        </div>
        """)

    # Build the data JS array for export
    def js_safe(s):
        return (s or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")

    data_js_rows = []
    for idx, row in enumerate(rows):
        data_js_rows.append(
            f'{{idx:{idx}, file:"{js_safe(row["file"])}", '
            f'invoice_no:"{js_safe(row.get("invoice_no",""))}", '
            f'source:"{js_safe(row.get("source",""))}"}}'
        )

    html_out = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>DN Associates - {engine_label} Review ({len(rows)} files)</title>
<style>
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
body {{ font-family: 'Segoe UI', system-ui, sans-serif; background: #f0f2f5; color: #1a1a1a; }}

.header {{
    background: linear-gradient(135deg, #1e3a5f 0%, #2d5a87 100%);
    color: white; padding: 20px 32px; position: sticky; top: 0; z-index: 100;
    display: flex; align-items: center; justify-content: space-between;
    box-shadow: 0 2px 8px rgba(0,0,0,.3);
}}
.header h1 {{ font-size: 22px; font-weight: 600; }}
.header .stats {{ font-size: 14px; opacity: .9; }}
.header .actions {{ display: flex; gap: 10px; }}
.header .actions button {{
    padding: 8px 18px; border: none; border-radius: 6px; cursor: pointer;
    font-size: 13px; font-weight: 600;
}}
.btn-export {{ background: #34d399; color: #064e3b; }}
.btn-export:hover {{ background: #6ee7b7; }}
.btn-summary {{ background: #fbbf24; color: #78350f; }}
.btn-summary:hover {{ background: #fcd34d; }}
.btn-mark-all {{ background: #818cf8; color: #312e81; }}
.btn-mark-all:hover {{ background: #a5b4fc; }}

.progress-bar {{
    background: #e5e7eb; height: 6px; width: 100%; position: sticky; top: 72px; z-index: 99;
}}
.progress-fill {{
    height: 100%; background: #34d399; transition: width .3s;
}}

.container {{ max-width: 1400px; margin: 0 auto; padding: 20px; }}

.card {{
    background: white; border-radius: 10px; margin-bottom: 16px;
    box-shadow: 0 1px 4px rgba(0,0,0,.1); overflow: hidden;
    border-left: 5px solid #d1d5db;
    transition: border-color .2s;
}}
.card.verdict-correct {{ border-left-color: #34d399; }}
.card.verdict-wrong {{ border-left-color: #f87171; }}
.card.verdict-partial {{ border-left-color: #fbbf24; }}

.card-header {{
    padding: 12px 20px; background: #f9fafb; border-bottom: 1px solid #e5e7eb;
    display: flex; align-items: center; gap: 12px;
}}
.file-num {{ font-weight: 700; color: #6b7280; font-size: 14px; }}
.file-name {{ font-weight: 600; font-size: 15px; flex: 1; }}
.verdict-badge {{
    padding: 4px 12px; border-radius: 12px; font-size: 12px; font-weight: 700;
    text-transform: uppercase; background: #e5e7eb; color: #6b7280;
}}
.verdict-badge.correct {{ background: #d1fae5; color: #065f46; }}
.verdict-badge.wrong {{ background: #fee2e2; color: #991b1b; }}
.verdict-badge.partial {{ background: #fef3c7; color: #92400e; }}

.card-body {{ display: flex; gap: 20px; padding: 16px 20px; }}
.img-panel {{ flex: 0 0 50%; max-height: 700px; overflow: auto; }}
.doc-img {{ width: 100%; cursor: zoom-in; border-radius: 4px; border: 1px solid #e5e7eb; }}
.doc-img.zoomed {{ position: fixed; top: 0; left: 0; width: 100vw; height: 100vh; object-fit: contain; z-index: 200; background: rgba(0,0,0,.85); border: none; border-radius: 0; cursor: zoom-out; }}
.no-img {{ padding: 40px; background: #fef2f2; color: #991b1b; text-align: center; border-radius: 4px; }}

.fields-panel {{ flex: 1; }}
.fields-table {{ width: 100%; border-collapse: collapse; margin-bottom: 16px; }}
.fields-table th {{ text-align: left; padding: 6px 10px; background: #f9fafb; color: #6b7280; font-size: 13px; width: 120px; }}
.fields-table td {{ padding: 6px 10px; font-size: 14px; }}
.extracted-val {{ font-weight: 700; color: #1e3a5f; font-size: 17px; letter-spacing: 0.5px; }}

.review-section {{ border-top: 1px solid #e5e7eb; padding-top: 12px; }}
.verdict-row {{ display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }}
.verdict-label {{ font-weight: 600; font-size: 13px; color: #6b7280; margin-right: 4px; }}
.btn {{ padding: 6px 16px; border: 2px solid transparent; border-radius: 6px; cursor: pointer; font-size: 13px; font-weight: 600; transition: all .15s; }}
.btn-correct {{ background: #ecfdf5; color: #065f46; border-color: #a7f3d0; }}
.btn-correct:hover, .btn-correct.active {{ background: #34d399; color: white; }}
.btn-wrong {{ background: #fef2f2; color: #991b1b; border-color: #fecaca; }}
.btn-wrong:hover, .btn-wrong.active {{ background: #f87171; color: white; }}
.btn-partial {{ background: #fffbeb; color: #92400e; border-color: #fde68a; }}
.btn-partial:hover, .btn-partial.active {{ background: #fbbf24; color: white; }}

.corrections-row, .notes-row {{ margin-bottom: 8px; }}
.corrections-row label, .notes-row label {{ font-size: 12px; color: #6b7280; display: block; margin-bottom: 2px; }}
.corrections-row input, .notes-row input {{
    width: 100%; padding: 6px 10px; border: 1px solid #d1d5db; border-radius: 4px;
    font-size: 13px; margin-bottom: 6px;
}}
.corrections-row input:focus, .notes-row input:focus {{ outline: none; border-color: #60a5fa; box-shadow: 0 0 0 3px rgba(96,165,250,.2); }}

.summary-modal {{
    display: none; position: fixed; top: 0; left: 0; width: 100vw; height: 100vh;
    background: rgba(0,0,0,.6); z-index: 300; justify-content: center; align-items: center;
}}
.summary-modal.open {{ display: flex; }}
.summary-content {{
    background: white; border-radius: 12px; padding: 32px; max-width: 500px; width: 90%;
    box-shadow: 0 20px 60px rgba(0,0,0,.3);
}}
.summary-content h2 {{ margin-bottom: 16px; }}
.summary-content table {{ width: 100%; border-collapse: collapse; }}
.summary-content td, .summary-content th {{ padding: 8px 12px; text-align: left; border-bottom: 1px solid #e5e7eb; }}
.summary-content .close-btn {{ margin-top: 16px; padding: 8px 24px; background: #1e3a5f; color: white; border: none; border-radius: 6px; cursor: pointer; }}

@media (max-width: 900px) {{
    .card-body {{ flex-direction: column; }}
    .img-panel {{ flex: none; max-height: 400px; }}
}}
</style>
</head>
<body>

<div class="header">
    <div>
        <h1>DN Associates &mdash; {engine_label} Review</h1>
        <div class="stats">{len(rows)} predicted files &middot; BabyDataset POD &middot; <span id="reviewed-count">0</span>/{len(rows)} reviewed</div>
    </div>
    <div class="actions">
        <button class="btn-mark-all" onclick="markAllCorrect()">Mark All Correct</button>
        <button class="btn-summary" onclick="showSummary()">Summary</button>
        <button class="btn-export" onclick="exportCSV()">Export Ground Truth CSV</button>
    </div>
</div>

<div class="progress-bar"><div class="progress-fill" id="progress-fill" style="width:0%"></div></div>

<div class="container">
{''.join(cards)}
</div>

<div class="summary-modal" id="summary-modal">
    <div class="summary-content">
        <h2>Review Summary</h2>
        <table>
            <tr><th>Metric</th><th>Count</th></tr>
            <tr><td>Total predicted</td><td>{len(rows)}</td></tr>
            <tr><td style="color:#065f46">Correct</td><td id="sum-correct">0</td></tr>
            <tr><td style="color:#991b1b">Wrong</td><td id="sum-wrong">0</td></tr>
            <tr><td style="color:#92400e">Partial</td><td id="sum-partial">0</td></tr>
            <tr><td style="color:#6b7280">Pending</td><td id="sum-pending">{len(rows)}</td></tr>
            <tr><th>Accuracy</th><th id="sum-accuracy">-</th></tr>
        </table>
        <button class="close-btn" onclick="closeSummary()">Close</button>
    </div>
</div>

<script>
const TOTAL = {len(rows)};
const data = [{','.join(data_js_rows)}];
const verdicts = new Array(TOTAL).fill('');

function setVerdict(idx, v) {{
    verdicts[idx] = v;
    const badge = document.getElementById('badge-' + idx);
    badge.textContent = v.charAt(0).toUpperCase() + v.slice(1);
    badge.className = 'verdict-badge ' + v;
    const card = document.getElementById('card-' + idx);
    card.className = 'card verdict-' + v;
    card.querySelectorAll('.verdict-row .btn').forEach(b => b.classList.remove('active'));
    card.querySelector('.btn-' + v).classList.add('active');
    updateProgress();
}}

function markAllCorrect() {{
    for (let i = 0; i < TOTAL; i++) {{
        if (verdicts[i] === '') setVerdict(i, 'correct');
    }}
}}

function updateProgress() {{
    const reviewed = verdicts.filter(v => v !== '').length;
    document.getElementById('reviewed-count').textContent = reviewed;
    document.getElementById('progress-fill').style.width = (100 * reviewed / TOTAL) + '%';
}}

function showSummary() {{
    const correct = verdicts.filter(v => v === 'correct').length;
    const wrong   = verdicts.filter(v => v === 'wrong').length;
    const partial = verdicts.filter(v => v === 'partial').length;
    const pending = verdicts.filter(v => v === '').length;
    const reviewed = correct + wrong + partial;
    const acc = reviewed > 0 ? (100 * correct / reviewed).toFixed(1) + '%' : '-';
    document.getElementById('sum-correct').textContent = correct;
    document.getElementById('sum-wrong').textContent = wrong;
    document.getElementById('sum-partial').textContent = partial;
    document.getElementById('sum-pending').textContent = pending;
    document.getElementById('sum-accuracy').textContent = acc;
    document.getElementById('summary-modal').classList.add('open');
}}

function closeSummary() {{
    document.getElementById('summary-modal').classList.remove('open');
}}

function toggleZoom(img) {{
    img.classList.toggle('zoomed');
}}

document.addEventListener('keydown', e => {{
    if (e.key === 'Escape') {{
        document.querySelectorAll('.zoomed').forEach(el => el.classList.remove('zoomed'));
        closeSummary();
    }}
}});

function exportCSV() {{
    let lines = ['file,predicted_invoice,source,verdict,correct_invoice,notes'];
    for (let i = 0; i < TOTAL; i++) {{
        const d = data[i];
        const corrInv = document.getElementById('corr-inv-' + i).value.replace(/"/g, '""');
        const notes   = document.getElementById('notes-' + i).value.replace(/"/g, '""');
        lines.push([
            '"' + d.file + '"',
            '"' + d.invoice_no + '"',
            '"' + d.source + '"',
            verdicts[i] || 'pending',
            '"' + corrInv + '"',
            '"' + notes + '"'
        ].join(','));
    }}
    const blob = new Blob([lines.join('\\n')], {{type: 'text/csv'}});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'ground_truth_review.csv';
    a.click();
    URL.revokeObjectURL(url);
}}
</script>
</body>
</html>"""

    out_path.write_text(html_out, encoding="utf-8")
    print(f"\nReview page written: {out_path}")
    print(f"Open in browser to review {len(rows)} predicted documents.")
    print(f"Click images to zoom. Mark each Correct/Wrong/Partial. Export CSV when done.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate HTML review report")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    generate_html(args.csv, args.dataset, args.out)
