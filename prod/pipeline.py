"""
Batch orchestrator — discovers files for one doc type (or ALL three) and OCRs
each one in an isolated subprocess, with timeout, MKL-crash retry, a structured
CSV, and an audit manifest.

DECISIONS:
 * Subprocess per file (see ocr_worker): fault + memory isolation.
 * Bounded concurrency, NOT threads-running-OCR. PaddleOCR/pypdfium2 are not
   thread-safe, and the work is RAM-bound: each OCR file needs a whole PaddleOCR
   process (~1-2 GB, capped). So we run N isolated SUBPROCESSES at once,
   supervised by N threads that only block on subprocess I/O — Paddle never runs
   in a thread. N is sized to fit RAM (`_safe_workers`), so "run all three types
   concurrently" stays under the memory ceiling instead of OOMing (the PI wall).
 * EVERY input produces a row, even on crash/timeout (status=ERROR). WHY: the
   zero-false-negative rule — an unprocessed crore document must surface as a
   visible ERROR, not a silent gap.
 * Emit a JSON manifest (config, counts, timing) alongside the CSV — audit trail.
"""
import argparse
import csv
import json
import os
import signal
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

from prod.config import SUPPORTED_EXT, DOC_TYPES, doc_type_config
from prod.cache import ResultCache
from prod.ocr_worker import digital_text_result
from prod.db_check import in_db as db_in_db

APP_DIR = Path(__file__).resolve().parent.parent   # my-python-app/ (so `-m prod.*` resolves)
PYTHON = sys.executable
MKL_CRASH_CODE = 3221225477  # 0xC0000005

CSV_FIELDS = [
    "file", "doc_type", "number", "source", "status", "in_db", "elapsed_s", "error",
]


def _safe_workers(per_proc_gb: float = 5.5, headroom_gb: float = 2.5, hard_cap: int = 6) -> int:
    """How many isolated PaddleOCR subprocesses fit in RAM at once. CONSERVATIVE
    on purpose: measured peak (PaddleOCR + a native scan) spikes well past the
    steady ~1-2 GB, and 2 concurrent workers MKL-crashed an 8 GB box in testing.
    So per_proc=5.5/headroom=2.5: 8 GB yields 1 (serial), 16 GB yields 2 (the
    Hetzner test OOM-killed a worker at 3), 32 GB yields 5. Clamped to CPU count +
    hard cap; falls back to 1 if
    RAM can't be read. Override with --ocr-workers when you know your box."""
    total_gb = None
    try:
        import psutil
        total_gb = psutil.virtual_memory().total / 1e9
    except Exception:
        try:  # Linux without psutil
            with open("/proc/meminfo") as f:
                for line in f:
                    if line.startswith("MemTotal:"):
                        total_gb = int(line.split()[1]) / 1e6
                        break
        except Exception:
            total_gb = None
    cpu = os.cpu_count() or 2
    if not total_gb:
        return 1
    n = int((total_gb - headroom_gb) // per_proc_gb)
    return max(1, min(n, cpu, hard_cap))


def _kill_tree(proc) -> None:
    """Hard-kill a process AND its children. subprocess timeout only signals the
    direct child; PaddleOCR's worker can leave the tree alive (the 36-minute
    hang). Windows: taskkill /T /F kills the whole tree. POSIX: the child is its
    own session leader (start_new_session below), so killpg reaps the group."""
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True)
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)  # kill the whole group
            except (ProcessLookupError, PermissionError):
                proc.kill()  # fall back to the direct child
    except Exception:
        pass
    try:
        proc.wait(timeout=10)
    except Exception:
        pass


def ocr_one(doc_type: str, file_path: Path, timeout: int, retries: int = 3) -> dict:
    last = ""
    for attempt in range(1, retries + 1):
        proc = subprocess.Popen(
            [PYTHON, "-m", "prod.ocr_worker", doc_type, str(file_path)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(APP_DIR),
            # POSIX: give the child its own session/process group so _kill_tree
            # can killpg the whole PaddleOCR tree on timeout. No-op on Windows.
            start_new_session=True,
        )
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)  # enforce the timeout for real
            return {"error": f"timeout >{timeout}s (killed)"}
        out = (out or "").strip()
        if out:
            try:
                return json.loads(out.splitlines()[-1])
            except json.JSONDecodeError:
                last = f"bad worker output: {out[:150]}"
                break
        last = f"exit {proc.returncode}: {(err or '').strip()[:200] or 'no output'}"
        # Retry transient crashes: Windows MKL access-violation, OR an OOM/SIGKILL
        # (negative code on POSIX, 137 = 128+9) when a concurrent neighbour spiked
        # RAM — by the next attempt a neighbour has usually finished and freed it.
        rc = proc.returncode
        transient = rc == MKL_CRASH_CODE or (rc is not None and rc < 0) or rc == 137
        if not transient or attempt == retries:
            break
        time.sleep(3)
    return {"error": last}


# ---------------------------------------------------------------------------
# Reusable phases (shared by run() for one type and run_all() for all three)
# ---------------------------------------------------------------------------
def _discover(dataset: Path, offset: int, limit: int | None) -> list[Path]:
    files = sorted(f for f in dataset.iterdir() if f.suffix.lower() in SUPPORTED_EXT)
    files = files[offset:]
    if limit:
        files = files[:limit]
    return files


def _phase01(doc_type: str, files: list[Path], cache: ResultCache, text_workers: int):
    """Phase 0 (content-hash cache) + Phase 1 (parallel text-layer for digital
    PDFs — paddle-free, memory-free). Returns (by_file, timings, ocr_jobs) where
    ocr_jobs = [(doc_type, fp, key), ...] still needing real OCR."""
    by_file: dict[str, dict] = {}
    timings: dict[str, float] = {}
    pending = []
    for fp in files:
        key = cache.key(fp, doc_type)
        hit = cache.get(key)
        if hit is not None:
            by_file[fp.name] = {**hit, "_cache": True}; timings[fp.name] = 0.0
        else:
            pending.append((fp, key))
    print(f"[{doc_type}] Phase 0 cache: {len(files)-len(pending)} hit, {len(pending)} to process")

    ocr_jobs: list[tuple] = []
    t1 = time.time()
    mode = "parallel"
    try:
        # PROCESSES not threads: pypdfium2 is NOT thread-safe (segfaults shared);
        # separate processes each get their own. Falls back to serial if the box
        # can't spawn a pool.
        with ProcessPoolExecutor(max_workers=text_workers) as ex:
            futs = {ex.submit(digital_text_result, doc_type, fp): (fp, key) for fp, key in pending}
            for fut in as_completed(futs):
                fp, key = futs[fut]
                r = fut.result()
                if r is not None:
                    by_file[fp.name] = r; cache.put(key, r); timings[fp.name] = 0.0
                else:
                    ocr_jobs.append((doc_type, fp, key))
    except Exception as exc:
        mode = f"serial (pool unavailable: {type(exc).__name__})"
        ocr_jobs = []
        for fp, key in pending:
            r = digital_text_result(doc_type, fp)
            if r is not None:
                by_file[fp.name] = r; cache.put(key, r); timings[fp.name] = 0.0
            else:
                ocr_jobs.append((doc_type, fp, key))
    print(f"[{doc_type}] Phase 1 text-layer ({mode}): {len(pending)-len(ocr_jobs)} resolved "
          f"in {time.time()-t1:.1f}s | {len(ocr_jobs)} need OCR")
    return by_file, timings, ocr_jobs


def _print_job(dt: str, fp: Path, r: dict, el: float, done: int, total: int) -> None:
    status = "ERROR" if r.get("error") else ("REVIEW" if r.get("number") else "BLANK")
    print(f"  [{done}/{total}] {dt} {fp.name[:26]:<26} "
          f"{(r.get('number') or r.get('error') or '-'):<22} {status:<7} {el:>4.0f}s", flush=True)


def _run_jobs(ocr_jobs: list[tuple], timeout: int, ocr_workers: int,
              sinks: dict, cache: ResultCache) -> None:
    """Phase 2 — run OCR jobs through a bounded thread pool. Each thread
    supervises ONE isolated subprocess (ocr_one), so live concurrency == thread
    count == subprocess count, which `ocr_workers` keeps under the RAM ceiling.
    `sinks` maps doc_type -> (by_file, timings). Result handling runs in THIS
    thread inside as_completed (no shared-dict races); only ocr_one runs in the
    worker threads, and that just blocks on subprocess I/O — Paddle is in the
    children, never in a thread."""
    if not ocr_jobs:
        return
    print(f"Phase 2 OCR: {len(ocr_jobs)} file(s) | {ocr_workers} concurrent subprocess(es)")

    def work(job):
        dt, fp, key = job
        t0 = time.time()
        r = ocr_one(dt, fp, timeout)
        return job, r, time.time() - t0

    # CHECKPOINT after every file: persist the cache as each result lands so an
    # interrupted run (laptop sleep, crash, timeout, reboot) keeps its progress
    # and a re-run RESUMES from the cache instead of redoing everything. The
    # cache is a small JSON write (~tens of KB) and OCR files take ~seconds-to-
    # minutes each, so per-file save cost is negligible vs. the work it protects.
    done = 0
    if ocr_workers > 1:
        with ThreadPoolExecutor(max_workers=ocr_workers) as pool:
            for fut in as_completed([pool.submit(work, j) for j in ocr_jobs]):
                (dt, fp, key), r, el = fut.result()
                bf, tm = sinks[dt]
                bf[fp.name] = r; tm[fp.name] = el; cache.put(key, r); cache.save()
                done += 1
                _print_job(dt, fp, r, el, done, len(ocr_jobs))
    else:  # serial — preserves the original single-process behavior
        for j in ocr_jobs:
            (dt, fp, key), r, el = work(j)
            bf, tm = sinks[dt]
            bf[fp.name] = r; tm[fp.name] = el; cache.put(key, r); cache.save()
            done += 1
            _print_job(dt, fp, r, el, done, len(ocr_jobs))


def _assemble_write(doc_type: str, dataset: Path, files: list[Path], by_file: dict,
                    timings: dict, out_csv: Path, t_start: float, ocr_workers: int):
    """Assemble rows in original file order, write CSV + audit manifest, print
    the summary. Every input yields a row (no silent drops)."""
    rows, counts = [], {"REVIEW": 0, "BLANK": 0, "ERROR": 0}
    for fp in files:
        r = by_file.get(fp.name, {"error": "not processed"})
        err = r.get("error", "")
        num = "" if err else r.get("number", "")
        status = "ERROR" if err else ("REVIEW" if num else "BLANK")
        counts[status] = counts.get(status, 0) + 1
        rows.append({
            "file": fp.name, "doc_type": doc_type.upper(), "number": num,
            "source": r.get("source", ""), "status": status,
            "in_db": db_in_db(doc_type, num), "elapsed_s": f"{timings.get(fp.name, 0):.1f}",
            "error": err,
        })

    out_csv.parent.mkdir(parents=True, exist_ok=True)
    with open(out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS); w.writeheader(); w.writerows(rows)

    total = len(files)
    extracted = sum(1 for r in rows if r["number"])
    on_rec = sum(1 for r in rows if r["in_db"] == "YES")
    off_rec = sum(1 for r in rows if r["in_db"] == "NO")
    manifest = {
        "run_at": datetime.now().isoformat(timespec="seconds"),
        "doc_type": doc_type.upper(), "dataset": str(dataset), "files": total,
        "extracted": extracted, "status_counts": counts,
        "total_seconds": round(time.time() - t_start, 1),
        "ocr_workers": ocr_workers,
        "python": sys.version.split()[0],
        "engines": "PaddleOCR only (Tesseract removed); pypdfium2 PDF text layer",
        "review": "ALL files require manual review (no auto-accept, no confidence scoring)",
        "csv": str(out_csv),
    }
    out_csv.with_suffix(".manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    print("\n" + "=" * 100)
    print(f"[{doc_type}] TOTAL {total} | EXTRACTED {extracted} ({100*extracted/total:.1f}%) | "
          f"REVIEW {counts.get('REVIEW',0)} BLANK {counts.get('BLANK',0)} ERROR {counts.get('ERROR',0)}")
    print(f"[{doc_type}] vs records: ON-RECORD {on_rec} | NOT-ON-RECORD {off_rec}  (all -> manual review)")
    print("=" * 100)
    return rows, counts


# ---------------------------------------------------------------------------
# Public entry points
# ---------------------------------------------------------------------------
def run(doc_type: str, dataset: Path, out_csv: Path, timeout: int, limit: int | None,
        text_workers: int = 4, ocr_workers: int = 1, offset: int = 0):
    """One doc type. ocr_workers defaults to 1 (serial) — the original, verified
    behaviour. Pass >1 to OCR several files concurrently (RAM permitting)."""
    files = _discover(dataset, offset, limit)
    if not files:
        print(f"No files in {dataset}"); sys.exit(1)

    cfg = doc_type_config(doc_type)
    print(f"\nDoc type : {doc_type.upper()} ({cfg['label']}) — field: {cfg['field_name']}")
    print(f"Dataset  : {dataset}  ({len(files)} files)")
    print(f"Output   : {out_csv}\n")

    t_start = time.time()
    cache = ResultCache(APP_DIR / "prod_cache.json")
    by_file, timings, ocr_jobs = _phase01(doc_type, files, cache, text_workers)
    _run_jobs(ocr_jobs, timeout, ocr_workers, {doc_type: (by_file, timings)}, cache)
    cache.save()
    rows, _ = _assemble_write(doc_type, dataset, files, by_file, timings, out_csv, t_start, ocr_workers)
    return rows


def run_all(timeout: int, limit: int | None = None, text_workers: int = 4,
            ocr_workers: int | None = None, offset: int = 0,
            serial_types: tuple = ("PI",)):
    """All three types through ONE memory-bounded OCR pool. From the operator's
    view POD+PI+PO run concurrently, but only `ocr_workers` PaddleOCR subprocesses
    are ever alive at once, so peak RAM stays bounded — this is the safe way to
    'run all three at once' on a 16 GB box (vs three full-tilt batches that OOM)."""
    ocr_workers = ocr_workers or _safe_workers()
    print(f"\n=== RUN ALL TYPES — {ocr_workers} concurrent OCR subprocess(es), RAM-bounded ===")
    cache = ResultCache(APP_DIR / "prod_cache.json")
    t_start = time.time()

    state: dict[str, dict] = {}
    merged_jobs: list[tuple] = []
    for dt in DOC_TYPES:
        dataset = doc_type_config(dt)["dataset"]
        if not dataset.exists():
            print(f"[{dt}] dataset missing ({dataset}) — skipping"); continue
        files = _discover(dataset, offset, limit)
        if not files:
            print(f"[{dt}] no files in {dataset} — skipping"); continue
        by_file, timings, ocr_jobs = _phase01(dt, files, cache, text_workers)
        state[dt] = {"files": files, "dataset": dataset, "by_file": by_file,
                     "timings": timings, "out_csv": APP_DIR / f"prod_results_{dt}.csv"}
        merged_jobs.extend(ocr_jobs)

    if not state:
        print("No datasets found for any type."); return {}

    # Schedule: light types (POD/PO) run concurrently; heavy types (PI - dense
    # scans that OOM-kill a 16 GB box when two collide) run SERIALLY so each gets
    # the whole machine. Keeps the fast types parallel while making PI reliable.
    heavy = frozenset(t.upper() for t in serial_types)
    sinks = {dt: (s["by_file"], s["timings"]) for dt, s in state.items()}
    concurrent_jobs = [j for j in merged_jobs if j[0] not in heavy]
    serial_jobs = [j for j in merged_jobs if j[0] in heavy]
    if concurrent_jobs:
        kinds = ",".join(sorted(set(j[0] for j in concurrent_jobs)))
        print(f"-- concurrent pass ({ocr_workers} workers): {len(concurrent_jobs)} file(s) [{kinds}]")
        _run_jobs(concurrent_jobs, timeout, ocr_workers, sinks, cache)
    if serial_jobs:
        print(f"-- serial pass (1 worker): {len(serial_jobs)} file(s) [{','.join(sorted(heavy))}]")
        _run_jobs(serial_jobs, timeout, 1, sinks, cache)
    cache.save()

    results = {}
    for dt, s in state.items():
        rows, _ = _assemble_write(dt, s["dataset"], s["files"], s["by_file"],
                                  s["timings"], s["out_csv"], t_start, ocr_workers)
        results[dt] = {"rows": rows, "out_csv": s["out_csv"], "dataset": s["dataset"]}
    print(f"\nALL TYPES DONE in {time.time()-t_start:.1f}s")
    return results


def main():
    ap = argparse.ArgumentParser(description="Production OCR batch (one type or --all)")
    ap.add_argument("doc_type", nargs="?", choices=["POD", "PI", "PO", "pod", "pi", "po"])
    ap.add_argument("--all", action="store_true", help="run POD, PI and PO through one bounded pool")
    ap.add_argument("--dataset", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--timeout", type=int, default=240)
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--offset", type=int, default=0, help="skip first N files (chunked runs)")
    ap.add_argument("--text-workers", type=int, default=4, help="parallel text-layer processes")
    ap.add_argument("--ocr-workers", type=int, default=None,
                    help="concurrent OCR subprocesses (default: auto from RAM; 1 = serial)")
    args = ap.parse_args()

    if args.all:
        run_all(args.timeout, args.limit, args.text_workers, args.ocr_workers, args.offset)
        return
    if not args.doc_type:
        ap.error("give a doc type (POD/PI/PO) or --all")
    cfg = doc_type_config(args.doc_type)
    dataset = args.dataset or cfg["dataset"]
    out_csv = args.out or (APP_DIR / f"prod_results_{args.doc_type.upper()}.csv")
    run(args.doc_type.upper(), dataset, out_csv, args.timeout, args.limit,
        text_workers=args.text_workers, ocr_workers=args.ocr_workers or 1, offset=args.offset)


if __name__ == "__main__":
    main()
