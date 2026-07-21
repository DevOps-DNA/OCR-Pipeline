"""
Landing page: choose POD / PI / PO -> that type's swipe-deck review screen.
Same brand system as review.py (deep navy + cyan, DN Associates). Cards lift and
tilt in 3D on hover. A type is 'ready' only if its CSV is from the current
pipeline (has in_db); otherwise the card is disabled with an honest note.
"""
import csv
import html as html_mod
from pathlib import Path

from prod.config import doc_type_config
from prod.review import build

APP_DIR = Path(__file__).resolve().parent.parent

LOGO = ('<svg width="30" height="30" viewBox="0 0 24 24" fill="none">'
        '<defs><linearGradient id="dna" x1="2" y1="2" x2="22" y2="22"><stop stop-color="#2ad7e6"/><stop offset="1" stop-color="#5fe6f2"/></linearGradient></defs>'
        '<path d="M7 2.5c0 5.5 10 6.5 10 12.5M17 2.5c0 5.5-10 6.5-10 12.5M7 21.5c0-3 10-4.5 10-6.5M17 21.5c0-3-10-4.5-10-6.5" stroke="url(#dna)" stroke-width="1.5" stroke-linecap="round"/>'
        '<path d="M8.4 5.5h7.2M9 8.5h6M9 15h6M8.4 18h7.2" stroke="url(#dna)" stroke-width="1.2" stroke-linecap="round" opacity=".75"/></svg>')


def _stats(csv_path: Path):
    if not csv_path.exists():
        return None
    with open(csv_path, encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if not rows or "in_db" not in (rows[0] or {}):
        return None
    return {
        "total": len(rows),
        "on": sum(1 for r in rows if r.get("in_db") == "YES"),
        "off": sum(1 for r in rows if r.get("in_db") == "NO"),
        "none": sum(1 for r in rows if not r.get("number")),
    }


def build_index(out_path: Path = APP_DIR / "review_index.html") -> Path:
    cards = []
    for t in ("POD", "PI", "PO"):
        cfg = doc_type_config(t)
        csvp = APP_DIR / f"prod_results_{t}.csv"
        htmlp = APP_DIR / f"prod_results_{t}.html"
        st = _stats(csvp)
        if st:
            build(csvp, cfg["dataset"], htmlp, t)
            body = (f'<div class="big">{st["total"]}<span> files</span></div>'
                    f'<div class="row"><span class="pill p-ok">{st["on"]} on record</span>'
                    f'<span class="pill p-warn">{st["off"]} scrutinise</span>'
                    f'<span class="pill p-mut">{st["none"]} no number</span></div>'
                    f'<div class="go">open review →</div>')
            cards.append(f'<a class="card live" href="{htmlp.name}"><div class="k">{t}</div>'
                         f'<div class="l">{html_mod.escape(cfg["label"])}</div>'
                         f'<div class="f">field · {html_mod.escape(cfg["field_name"])}</div>{body}</a>')
        else:
            cards.append(f'<div class="card off"><div class="k">{t}</div>'
                         f'<div class="l">{html_mod.escape(cfg["label"])}</div>'
                         f'<div class="f">field · {html_mod.escape(cfg["field_name"])}</div>'
                         f'<div class="big mut">—</div><div class="go mut">run this type first</div></div>')

    html = f"""<!DOCTYPE html><html><head><meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>DN Associates · Document Review</title><style>
:root{{--bg0:#070b22;--bg1:#0b1238;--panel:#0f1740;--panel2:#141d4e;--line:rgba(120,160,255,.10);--line2:rgba(120,160,255,.22);
--txt:#eaf0ff;--mut:#8a94c4;--dim:#5a6498;--cyan:#2ad7e6;--cyan2:#5fe6f2;--coral:#ff7a8a;--mono:ui-monospace,'Cascadia Code',Consolas,monospace}}
*{{box-sizing:border-box;margin:0;padding:0}}
body{{min-height:100vh;background:radial-gradient(1100px 720px at 78% -12%,#16205e 0%,var(--bg1) 42%,var(--bg0) 100%);
color:var(--txt);font:14px/1.5 'Segoe UI Variable','Segoe UI',system-ui,sans-serif;display:flex;flex-direction:column;align-items:center;padding:8vh 24px 50px}}
.brand{{display:flex;align-items:center;gap:13px;margin-bottom:8px}}
.brand .wm{{font:800 26px/1 'Segoe UI',system-ui;letter-spacing:.3px}}.brand .wm b{{color:var(--cyan)}}.brand .wm span{{color:var(--txt)}}
.sub{{color:var(--mut);font-size:13.5px;margin-top:14px;max-width:660px;text-align:center}}.sub b{{color:var(--txt);font-weight:600}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:22px;width:100%;max-width:1020px;margin-top:48px;perspective:1500px}}
.card{{display:flex;flex-direction:column;gap:6px;background:var(--panel);border:1px solid var(--line2);border-radius:18px;padding:28px;
text-decoration:none;color:var(--txt);box-shadow:0 1px 0 rgba(255,255,255,.05) inset,0 26px 60px -28px rgba(0,0,0,.9);
transform-style:preserve-3d;transition:transform .3s cubic-bezier(.2,.85,.25,1),border-color .2s,box-shadow .3s}}
.card.live:hover{{transform:translateY(-7px) rotateX(3deg) translateZ(12px);border-color:var(--cyan);
box-shadow:0 1px 0 rgba(255,255,255,.07) inset,0 40px 80px -30px rgba(0,0,0,1),0 0 40px -16px var(--cyan)}}
.card.off{{opacity:.5}}
.k{{font:800 32px var(--mono);letter-spacing:1px;background:linear-gradient(120deg,var(--cyan),var(--cyan2));-webkit-background-clip:text;background-clip:text;color:transparent}}
.l{{font-size:15px;font-weight:600;color:var(--mut)}}
.f{{font-size:11px;color:var(--dim);text-transform:uppercase;letter-spacing:1px;margin-bottom:16px}}
.big{{font:700 36px var(--mono);margin:2px 0 12px}}.big span{{font:500 13px 'Segoe UI',system-ui;color:var(--dim)}}.big.mut{{color:var(--dim)}}
.row{{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:20px}}
.pill{{padding:3px 11px;border-radius:99px;font-size:11px;font-weight:650;border:1px solid var(--line)}}
.p-ok{{color:var(--cyan)}}.p-warn{{color:var(--coral)}}.p-mut{{color:var(--dim)}}
.go{{margin-top:auto;font-size:13px;font-weight:700;color:var(--cyan)}}.go.mut{{color:var(--dim);font-weight:500}}
@media (prefers-reduced-motion:reduce){{*{{transition:none!important}}}}
</style></head><body>
<div class="brand">{LOGO}<span class="wm"><b>DN</b><span>Associates</span></span></div>
<p class="sub">Document review. Every file is verified by a human — no auto-accept. Numbers are checked
against the master sheet: <b>on record</b> = found, <b>scrutinise</b> = not found.</p>
<div class="grid">{''.join(cards)}</div>
</body></html>"""
    out_path.write_text(html, encoding="utf-8")
    print(f"Index page: {out_path}")
    return out_path


if __name__ == "__main__":
    build_index()
