"""
Production OCR pipeline for DN Associates.

Entry point: prod/run.py  (user selects POD / PI / PO, then the dual-engine
multi-threaded OCR runs over the chosen dataset).

Design is split so each concern is independently testable:
  config.py   -> doc-type registry (patterns, zones, render DPI, field label)
  extract.py  -> type-aware number extraction (no OCR, no I/O — pure regex)
  scoring.py  -> Paddle-anchored confidence + colour label (no OCR, no I/O)
  ocr_worker.py -> ONE file end-to-end (render + 2-thread OCR + QR + combine)
  pipeline.py -> batch orchestrator (subprocess isolation, retry, manifest)
  review.py   -> type-aware HTML review page
"""
__all__ = ["config", "extract", "scoring"]
