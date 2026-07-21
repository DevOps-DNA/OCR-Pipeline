"""
Merged review page for the combined Paddle+Tesseract benchmark.

Reads combined_results.csv and renders one card per document showing:
  - the image
  - the combined invoice number + a colour label (GREEN/YELLOW/ORANGE/RED) + confidence
  - a per-engine breakdown (Paddle vs Tesseract) so the reviewer sees WHY
  - on RED disagreement, both candidates are shown side-by-side to choose from
  - Correct / Wrong / Partial verdict buttons + notes, exportable to ground-truth CSV

Usage (any Python with PIL):
    python generate_combined_review.py
    python generate_combined_review.py --csv combined_results.csv --out combined_review.html
"""
import argparse
import base64
import csv
import html as html_mod
import io
import sys
from pathlib import Path

DEFAULT_CSV = Path(__file__).parent / "combined_results.csv"
DEFAULT_DATASET = Path("E:/DN Associates/Mock Run for Benchmarking/BabyDataset POD")
DEFAULT_OUT = Path(__file__).parent / "combined_review.html"

LABEL_TEXT = {
    "GREEN": "Both engines agree",
    "YELLOW": "Paddle only — verify",
    "ORANGE": "Tesseract only — verify carefully",
    "RED": "Engines disagree — pick correct",
    "GREY": "No extraction — manual",
}


def image_to_data_uri(img_path: Path, max_width: int = 900) -> str:
    try:
        from PIL import Image
        img = Image.open(img_path)
        w, h = img.size
        if w > max_width:
            scale = max_width / w
            img = img.resize((max_width, int(h * scale)), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=75)
        return f"data:image/jpeg;base64,{base64.b64encode(buf.getvalue()).decode()}"
    except Exception:
        return ""


def engine_cell(name: str, value: str, agree_state: str) -> str:
    """agree_state: 'match' | 'conflict' | 'silent'"""
    if not value:
        return f'<div class="eng eng-silent"><span class="eng-name">{name}</span><span class="eng-val">— (no read)</span></div>'
    mark = {"match": "✓", "conflict": "✗", "silent": ""}.get(agree_state, "")
    return (f'<div class="eng eng-{agree_state}"><span class="eng-name">{name}</span>'
            f'<span class="eng-val">{html_mod.escape(value)} {mark}</span></div>')


def generate_html(csv_path: Path, dataset_dir: Path, out_path: Path) -> None:
    with open(csv_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        print("No rows in CSV."); sys.exit(1)

    cards, data_js = [], []
    for idx, row in enumerate(rows):
        fname = row["file"]
        label = row.get("label", "GREY")
        conf = row.get("confidence", "0")
        paddle = row.get("paddle_invoice", "")
        tess = row.get("tess_invoice", "")
        combined = row.get("combined_invoice", "")
        agreement = row.get("agreement", "")

        # engine match states
        if agreement == "both_agree":
            p_state = t_state = "match"
        elif agreement == "disagree":
            p_state = t_state = "conflict"
        elif agreement == "paddle_only":
            p_state, t_state = "match", "silent"
        elif agreement == "tess_only":
            p_state, t_state = "silent", "match"
        else:
            p_state = t_state = "silent"

        data_uri = image_to_data_uri(dataset_dir / fname)
        img_tag = (f'<img src="{data_uri}" class="doc-img" onclick="toggleZoom(this)">'
                   if data_uri else f'<div class="no-img">Image not found: {fname}</div>')

        disagree_block = ""
        if agreement == "disagree":
            disagree_block = f"""
            <div class="pick-row">
              <label class="pick-label">Engines disagree — which matches the image?</label>
              <label class="pick"><input type="radio" name="pick-{idx}" value="{html_mod.escape(paddle)}"> Paddle: <b>{html_mod.escape(paddle)}</b></label>
              <label class="pick"><input type="radio" name="pick-{idx}" value="{html_mod.escape(tess)}"> Tesseract: <b>{html_mod.escape(tess)}</b></label>
              <label class="pick"><input type="radio" name="pick-{idx}" value=""> Neither / can't read</label>
            </div>"""

        cards.append(f"""
        <div class="card label-{label}" id="card-{idx}">
            <div class="card-header">
                <span class="file-num">#{idx+1}</span>
                <span class="file-name">{html_mod.escape(fname)}</span>
                <span class="conf-chip label-chip-{label}">{LABEL_TEXT.get(label,label)} &middot; {conf}</span>
                <span class="verdict-badge" id="badge-{idx}">Pending</span>
            </div>
            <div class="card-body">
                <div class="img-panel">{img_tag}</div>
                <div class="fields-panel">
                    <div class="combined-no">{html_mod.escape(combined) or '<span class="none">no extraction</span>'}</div>
                    <div class="engines">
                        {engine_cell("PaddleOCR", paddle, p_state)}
                        {engine_cell("Tesseract", tess, t_state)}
                    </div>
                    {disagree_block}
                    <div class="review-section">
                        <div class="verdict-row">
                            <label class="verdict-label">Verdict:</label>
                            <button class="btn btn-correct" onclick="setVerdict({idx},'correct')">Correct</button>
                            <button class="btn btn-wrong" onclick="setVerdict({idx},'wrong')">Wrong</button>
                            <button class="btn btn-partial" onclick="setVerdict({idx},'partial')">Partial</button>
                        </div>
                        <div class="notes-row">
                            <label>Correct Invoice No (if wrong):</label>
                            <input type="text" id="corr-{idx}" placeholder="Leave blank if extraction is right">
                            <label>Notes:</label>
                            <input type="text" id="notes-{idx}" placeholder="Optional reviewer notes">
                        </div>
                    </div>
                </div>
            </div>
        </div>""")

        def js(s): return (s or "").replace("\\", "\\\\").replace('"', '\\"')
        data_js.append(f'{{file:"{js(fname)}",combined:"{js(combined)}",paddle:"{js(paddle)}",'
                       f'tess:"{js(tess)}",label:"{js(label)}",conf:"{js(str(conf))}",agreement:"{js(agreement)}"}}')

    total = len(rows)
    n_green = sum(1 for r in rows if r.get("label") == "GREEN")
    n_red = sum(1 for r in rows if r.get("label") == "RED")
    n_amber = sum(1 for r in rows if r.get("label") in ("YELLOW", "ORANGE"))

    html_out = f"""<!DOCTYPE html><html lang="en"><head><meta charset="UTF-8">
<title>DN Associates — Combined OCR Review ({total} files)</title>
<style>
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font-family:'Segoe UI',system-ui,sans-serif;background:#f0f2f5;color:#1a1a1a}}
.header{{background:linear-gradient(135deg,#1e3a5f,#2d5a87);color:#fff;padding:18px 32px;position:sticky;top:0;z-index:100;display:flex;justify-content:space-between;align-items:center;box-shadow:0 2px 8px rgba(0,0,0,.3)}}
.header h1{{font-size:21px}}.header .stats{{font-size:13px;opacity:.9;margin-top:4px}}
.header .actions button{{padding:8px 16px;border:none;border-radius:6px;cursor:pointer;font-weight:600;font-size:13px;margin-left:8px}}
.btn-export{{background:#34d399;color:#064e3b}}.btn-summary{{background:#fbbf24;color:#78350f}}
.legend{{display:flex;gap:16px;padding:10px 32px;background:#fff;border-bottom:1px solid #e5e7eb;font-size:12px;font-weight:600}}
.legend span{{padding:3px 10px;border-radius:10px}}
.lg-GREEN{{background:#d1fae5;color:#065f46}}.lg-YELLOW{{background:#fef9c3;color:#854d0e}}
.lg-ORANGE{{background:#ffedd5;color:#9a3412}}.lg-RED{{background:#fee2e2;color:#991b1b}}
.container{{max-width:1400px;margin:0 auto;padding:20px}}
.card{{background:#fff;border-radius:10px;margin-bottom:16px;box-shadow:0 1px 4px rgba(0,0,0,.1);overflow:hidden;border-left:6px solid #d1d5db}}
.card.label-GREEN{{border-left-color:#34d399}}.card.label-YELLOW{{border-left-color:#facc15}}
.card.label-ORANGE{{border-left-color:#fb923c}}.card.label-RED{{border-left-color:#f87171}}.card.label-GREY{{border-left-color:#9ca3af}}
.card-header{{padding:12px 20px;background:#f9fafb;border-bottom:1px solid #e5e7eb;display:flex;align-items:center;gap:12px}}
.file-num{{font-weight:700;color:#6b7280}}.file-name{{font-weight:600;flex:1}}
.conf-chip{{padding:4px 12px;border-radius:12px;font-size:12px;font-weight:700}}
.label-chip-GREEN{{background:#d1fae5;color:#065f46}}.label-chip-YELLOW{{background:#fef9c3;color:#854d0e}}
.label-chip-ORANGE{{background:#ffedd5;color:#9a3412}}.label-chip-RED{{background:#fee2e2;color:#991b1b}}.label-chip-GREY{{background:#e5e7eb;color:#6b7280}}
.verdict-badge{{padding:4px 12px;border-radius:12px;font-size:12px;font-weight:700;text-transform:uppercase;background:#e5e7eb;color:#6b7280}}
.verdict-badge.correct{{background:#d1fae5;color:#065f46}}.verdict-badge.wrong{{background:#fee2e2;color:#991b1b}}.verdict-badge.partial{{background:#fef3c7;color:#92400e}}
.card-body{{display:flex;gap:20px;padding:16px 20px}}
.img-panel{{flex:0 0 50%;max-height:700px;overflow:auto}}
.doc-img{{width:100%;cursor:zoom-in;border:1px solid #e5e7eb;border-radius:4px}}
.doc-img.zoomed{{position:fixed;inset:0;width:100vw;height:100vh;object-fit:contain;z-index:200;background:rgba(0,0,0,.85);border:none;cursor:zoom-out}}
.no-img{{padding:40px;background:#fef2f2;color:#991b1b;text-align:center;border-radius:4px}}
.fields-panel{{flex:1}}
.combined-no{{font-size:26px;font-weight:800;color:#1e3a5f;letter-spacing:.5px;margin-bottom:14px}}
.combined-no .none{{font-size:15px;color:#9ca3af;font-weight:600}}
.engines{{display:flex;flex-direction:column;gap:6px;margin-bottom:14px}}
.eng{{display:flex;justify-content:space-between;padding:8px 12px;border-radius:6px;font-size:14px;border:1px solid #e5e7eb}}
.eng-name{{color:#6b7280;font-weight:600}}.eng-val{{font-weight:700}}
.eng-match{{background:#f0fdf4;border-color:#bbf7d0}}.eng-match .eng-val{{color:#15803d}}
.eng-conflict{{background:#fef2f2;border-color:#fecaca}}.eng-conflict .eng-val{{color:#b91c1c}}
.eng-silent{{background:#f9fafb}}.eng-silent .eng-val{{color:#9ca3af;font-weight:600}}
.pick-row{{background:#fff7ed;border:1px solid #fed7aa;border-radius:8px;padding:12px;margin-bottom:14px}}
.pick-label{{display:block;font-weight:700;color:#9a3412;margin-bottom:8px;font-size:13px}}
.pick{{display:block;padding:4px 0;font-size:14px;cursor:pointer}}
.review-section{{border-top:1px solid #e5e7eb;padding-top:12px}}
.verdict-row{{display:flex;align-items:center;gap:8px;margin-bottom:10px}}
.verdict-label{{font-weight:600;font-size:13px;color:#6b7280}}
.btn{{padding:6px 16px;border:2px solid transparent;border-radius:6px;cursor:pointer;font-weight:600;font-size:13px}}
.btn-correct{{background:#ecfdf5;color:#065f46;border-color:#a7f3d0}}.btn-correct:hover,.btn-correct.active{{background:#34d399;color:#fff}}
.btn-wrong{{background:#fef2f2;color:#991b1b;border-color:#fecaca}}.btn-wrong:hover,.btn-wrong.active{{background:#f87171;color:#fff}}
.btn-partial{{background:#fffbeb;color:#92400e;border-color:#fde68a}}.btn-partial:hover,.btn-partial.active{{background:#fbbf24;color:#fff}}
.notes-row label{{font-size:12px;color:#6b7280;display:block;margin:6px 0 2px}}
.notes-row input{{width:100%;padding:6px 10px;border:1px solid #d1d5db;border-radius:4px;font-size:13px}}
@media(max-width:900px){{.card-body{{flex-direction:column}}.img-panel{{flex:none;max-height:400px}}}}
</style></head><body>
<div class="header">
  <div><h1>DN Associates &mdash; Combined OCR Review</h1>
  <div class="stats">{total} files &middot; Paddle+Tesseract &middot; <span id="reviewed">0</span>/{total} reviewed</div></div>
  <div class="actions">
    <button class="btn-summary" onclick="showSummary()">Summary</button>
    <button class="btn-export" onclick="exportCSV()">Export Ground Truth CSV</button>
  </div>
</div>
<div class="legend">
  <span class="lg-GREEN">GREEN {n_green} · both agree</span>
  <span class="lg-YELLOW">AMBER {n_amber} · single engine</span>
  <span class="lg-RED">RED {n_red} · disagree / none — scrutinise</span>
</div>
<div class="container">{''.join(cards)}</div>
<script>
const TOTAL={total};
const data=[{','.join(data_js)}];
const verdicts=new Array(TOTAL).fill('');
function setVerdict(i,v){{verdicts[i]=v;const b=document.getElementById('badge-'+i);
 b.textContent=v[0].toUpperCase()+v.slice(1);b.className='verdict-badge '+v;
 const c=document.getElementById('card-'+i);c.querySelectorAll('.verdict-row .btn').forEach(x=>x.classList.remove('active'));
 c.querySelector('.btn-'+v).classList.add('active');
 document.getElementById('reviewed').textContent=verdicts.filter(x=>x).length;}}
function showSummary(){{const c=verdicts.filter(v=>v==='correct').length,w=verdicts.filter(v=>v==='wrong').length,
 p=verdicts.filter(v=>v==='partial').length,r=c+w+p;
 alert('Correct: '+c+'\\nWrong: '+w+'\\nPartial: '+p+'\\nPending: '+(TOTAL-r)+
 '\\nAccuracy (reviewed): '+(r? (100*c/r).toFixed(1)+'%':'-'));}}
function toggleZoom(img){{img.classList.toggle('zoomed');}}
document.addEventListener('keydown',e=>{{if(e.key==='Escape')document.querySelectorAll('.zoomed').forEach(x=>x.classList.remove('zoomed'));}});
function exportCSV(){{let L=['file,combined_invoice,paddle_invoice,tess_invoice,label,confidence,agreement,verdict,correct_invoice,notes'];
 for(let i=0;i<TOTAL;i++){{const d=data[i];
  const corr=(document.getElementById('corr-'+i).value||'').replace(/"/g,'""');
  const notes=(document.getElementById('notes-'+i).value||'').replace(/"/g,'""');
  L.push(['"'+d.file+'"','"'+d.combined+'"','"'+d.paddle+'"','"'+d.tess+'"',d.label,d.conf,d.agreement,
   verdicts[i]||'pending','"'+corr+'"','"'+notes+'"'].join(','));}}
 const b=new Blob([L.join('\\n')],{{type:'text/csv'}});const u=URL.createObjectURL(b);
 const a=document.createElement('a');a.href=u;a.download='combined_ground_truth.csv';a.click();URL.revokeObjectURL(u);}}
</script></body></html>"""
    out_path.write_text(html_out, encoding="utf-8")
    print(f"Review page written: {out_path}  ({total} files: {n_green} green, {n_amber} amber, {n_red} red)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Generate combined OCR review page")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args()
    generate_html(args.csv, args.dataset, args.out)
