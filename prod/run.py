"""
Production entry point — the user selects a document type, then the dual-engine
multi-threaded OCR runs and a review page is produced.

    python -m prod.run                 # interactive: prompts POD / PI / PO
    python -m prod.run --type PI       # non-interactive (for queue workers / cron)
    python -m prod.run --type POD --limit 10

DECISION: one command does select -> OCR -> review, but each stage is also a
standalone module (pipeline.py, review.py). WHY: interactive use today; tomorrow
a queue worker calls pipeline.run() directly with --type and no prompt. Same code
path, no rewrite when this moves onto a server.
"""
import argparse
from pathlib import Path

from prod.config import DOC_TYPES, doc_type_config
from prod import pipeline, review

APP_DIR = Path(__file__).resolve().parent.parent


def choose_type() -> str:
    print("\nSelect document type:")
    keys = list(DOC_TYPES)
    for i, k in enumerate(keys, 1):
        print(f"  {i}. {k:<4} — {DOC_TYPES[k]['label']}")
    while True:
        sel = input("Enter number or code: ").strip().upper()
        if sel in DOC_TYPES:
            return sel
        if sel.isdigit() and 1 <= int(sel) <= len(keys):
            return keys[int(sel) - 1]
        print("  invalid — try again")


def main():
    ap = argparse.ArgumentParser(description="DN Associates production OCR")
    ap.add_argument("--type", dest="doc_type", choices=list(DOC_TYPES) + [k.lower() for k in DOC_TYPES])
    ap.add_argument("--all", action="store_true", help="run POD, PI and PO together (RAM-bounded pool)")
    ap.add_argument("--dataset", type=Path, default=None)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--ocr-workers", type=int, default=None,
                    help="concurrent OCR subprocesses (default: auto from RAM; 1 = serial)")
    ap.add_argument("--no-review", action="store_true", help="skip HTML generation")
    args = ap.parse_args()

    if args.all:
        results = pipeline.run_all(args.timeout, args.limit, ocr_workers=args.ocr_workers)
        if not args.no_review:
            for dt, info in results.items():
                review.build(info["out_csv"], info["dataset"], info["out_csv"].with_suffix(".html"), dt)
                print(f"Open [{dt}]: {info['out_csv'].with_suffix('.html')}")
        return

    doc_type = (args.doc_type or choose_type()).upper()
    cfg = doc_type_config(doc_type)
    dataset = args.dataset or cfg["dataset"]
    out_csv = APP_DIR / f"prod_results_{doc_type}.csv"

    pipeline.run(doc_type, dataset, out_csv, args.timeout, args.limit,
                 ocr_workers=args.ocr_workers or 1)
    if not args.no_review:
        review.build(out_csv, dataset, out_csv.with_suffix(".html"), doc_type)
        print(f"\nOpen: {out_csv.with_suffix('.html')}")


if __name__ == "__main__":
    main()
