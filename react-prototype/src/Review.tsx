import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Canvas } from "@react-three/fiber";
import { ParticleCore } from "./three/ParticleCore";
import { DocViewer } from "./DocViewer";
import { fetchDocs, refreshValidation, uploadDoc, recordVerdict, pushToServer, getProgress } from "./api";
import type { DocType, DocumentData, ReviewStatus, Verdict } from "./types";

const TYPES: DocType[] = ["POD", "PI", "PO"];
const FIELD: Record<DocType, string> = { POD: "Invoice No", PI: "Invoice No", PO: "Order No" };

export function Review({ onHome }: { onHome: () => void }) {
  const [type, setType] = useState<DocType>("PO");
  const [docs, setDocs] = useState<DocumentData[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [cur, setCur] = useState(0);
  const [status, setStatus] = useState<ReviewStatus>("IDLE");
  const [verdicts, setVerdicts] = useState<Verdict[]>([]);
  const [corrections, setCorrections] = useState<string[]>([]);
  const [draft, setDraft] = useState("");
  const [paused, setPaused] = useState(false);

  // upload feedback
  const [uploading, setUploading] = useState(false);
  const [uploadMsg, setUploadMsg] = useState("");
  const fileRef = useRef<HTMLInputElement | null>(null);

  // refresh feedback
  const [refreshing, setRefreshing] = useState(false);
  const [syncedAt, setSyncedAt] = useState<string | null>(null);
  const [syncMsg, setSyncMsg] = useState("");
  const [pulse, setPulse] = useState(0);
  const docsRef = useRef<DocumentData[]>([]);

  // push-to-server + export menu
  const [pushing, setPushing] = useState(false);
  const [pushMsg, setPushMsg] = useState("");
  const [exportOpen, setExportOpen] = useState(false);

  const timer = useRef<number | null>(null);
  // reviewed map per type (file -> verdict), from the server, for resume + hydrate
  const reviewedRef = useRef<Record<string, Record<string, string>>>({});
  const [progReady, setProgReady] = useState(false);

  // 1) load progress first → pick the resume TYPE (first with pending work)
  useEffect(() => {
    getProgress()
      .then((p) => {
        const order: DocType[] = ["POD", "PI", "PO"];
        const maps: Record<string, Record<string, string>> = {};
        order.forEach((t) => { maps[t] = p.types[t]?.files || {}; });
        reviewedRef.current = maps;
        // resume the TYPE you were last on; else the first type with pending work
        const resume = p.last?.type
          || order.find((t) => (p.types[t]?.reviewed ?? 0) < (p.types[t]?.total ?? 0));
        if (resume) setType(resume);
      })
      .catch(() => {})
      .finally(() => setProgReady(true));
  }, []);

  // 2) load docs for the type, then hydrate verdicts + jump to first un-reviewed
  useEffect(() => {
    if (!progReady) return;
    const ac = new AbortController();
    setLoading(true);
    setError(null);
    fetchDocs(type, ac.signal)
      .then((r) => {
        const reviewed = reviewedRef.current[type] || {};
        setDocs(r.docs);
        setVerdicts(r.docs.map((d) => (reviewed[d.filename] as Verdict) || ""));
        setCorrections(new Array(r.docs.length).fill(""));
        const firstPending = r.docs.findIndex((d) => !reviewed[d.filename]);
        setCur(firstPending === -1 ? 0 : firstPending);   // resume where you left off
        setStatus("IDLE");
      })
      .catch((e) => { if (e.name !== "AbortError") setError(String(e.message || e)); })
      .finally(() => setLoading(false));
    return () => ac.abort();
  }, [type, progReady]);

  useEffect(() => {
    const onVis = () => setPaused(document.hidden);
    document.addEventListener("visibilitychange", onVis);
    return () => document.removeEventListener("visibilitychange", onVis);
  }, []);

  const doc = docs[cur] as DocumentData | undefined;

  const goto = useCallback((i: number) => {
    if (timer.current) window.clearTimeout(timer.current);
    setStatus("IDLE");
    setDraft("");
    setCur(Math.max(0, Math.min(docs.length - 1, i)));
  }, [docs.length]);

  // record verdict locally AND persist to the server (auto local save — the Sheet
  // is only updated on an explicit Push to Server).
  const record = useCallback((v: Verdict, correctNumber = "") => {
    setVerdicts((prev) => { const n = prev.slice(); n[cur] = v; return n; });
    if (correctNumber) setCorrections((prev) => { const n = prev.slice(); n[cur] = correctNumber; return n; });
    const d = docsRef.current[cur];
    if (d && v) {
      const number = correctNumber || d.extractedNumber || "";
      recordVerdict(type, d.filename, v, number).catch(() => {});
      (reviewedRef.current[type] = reviewedRef.current[type] || {})[d.filename] = v;
    }
  }, [cur, type]);

  const onCorrect = useCallback(() => {
    if (!doc?.extractedNumber) return;
    setStatus("MATCH");
    record("correct");
    timer.current = window.setTimeout(() => goto(cur + 1), 700);
  }, [doc, record, goto, cur]);

  const onWrong = useCallback(() => {
    setStatus("ERROR");
    record(doc?.extractedNumber ? "wrong" : "");
    setDraft(doc?.extractedNumber ?? "");
  }, [doc, record]);

  const onSave = useCallback(() => {
    record(doc?.extractedNumber ? "wrong" : "manual", draft.trim());
    setStatus("MATCH");
    timer.current = window.setTimeout(() => goto(cur + 1), 500);
  }, [doc, draft, record, goto, cur]);

  const onRefresh = useCallback(async () => {
    if (refreshing) return;
    setRefreshing(true);
    try {
      const r = await refreshValidation(type);
      let changed = 0;
      const next = docsRef.current.map((d) => {
        const v = r.rows[d.filename];
        if (v === undefined || v === d.in_db) return d;
        changed++;
        return { ...d, in_db: v, isScrutinised: v === "NO", statusText: v === "YES" ? "on record" : v === "NO" ? "not on record — scrutinise" : "not checked" };
      });
      setDocs(next);
      setSyncedAt(new Date().toLocaleTimeString());
      setSyncMsg(changed ? `${changed} UPDATED` : "NO CHANGES");
      setPulse((p) => p + 1);
    } catch {
      setSyncMsg("SYNC FAILED");
      setSyncedAt(new Date().toLocaleTimeString());
    } finally {
      setRefreshing(false);
    }
  }, [type, refreshing]);

  const onFile = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setUploading(true);
    setUploadMsg(`QUEUEING ${file.name}…`);
    try {
      const r = await uploadDoc(type, file);
      setUploadMsg(r.queued ? `✓ ${r.message}` : `FAILED · ${r.error || "unknown error"}`);
    } catch (err) {
      setUploadMsg(`FAILED · ${String((err as Error).message || err)}`);
    } finally {
      setUploading(false);
    }
  }, [type]);

  const exportCsv = useCallback(() => {
    const q = (s: string) => `"${String(s ?? "").replace(/"/g, '""')}"`;
    const lines = ["file,extracted_number,in_db,verdict,correct_number"];
    docs.forEach((d, i) => lines.push([q(d.filename), q(d.extractedNumber ?? ""), d.in_db, verdicts[i] || "pending", q(corrections[i] || "")].join(",")));
    const url = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
    const a = document.createElement("a");
    a.href = url; a.download = `ground_truth_${type}.csv`; a.click(); URL.revokeObjectURL(url);
  }, [docs, verdicts, corrections, type]);

  const pushAll = useCallback(async () => {
    if (pushing) return;
    setPushing(true);
    setPushMsg("PUSHING…");
    try {
      const r = await pushToServer();
      setPushMsg(r.ok ? `PUSHED ${r.pushed ?? 0} TO SERVER` : `FAILED · ${r.error || ""}`);
    } catch {
      setPushMsg("PUSH FAILED");
    } finally {
      setPushing(false);
    }
  }, [pushing]);

  useEffect(() => {
    const h = (e: KeyboardEvent) => {
      const inField = (e.target as HTMLElement)?.tagName === "INPUT";
      if (inField) { if (e.key === "Enter") onSave(); else if (e.key === "Escape") (e.target as HTMLElement).blur(); return; }
      if (e.key === "ArrowRight") goto(cur + 1);
      else if (e.key === "ArrowLeft") goto(cur - 1);
      else if (e.key === "c" || e.key === "C") onCorrect();
      else if (e.key === "w" || e.key === "W") onWrong();
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [cur, goto, onCorrect, onWrong, onSave]);

  useEffect(() => { docsRef.current = docs; }, [docs]);

  const reviewed = useMemo(() => verdicts.filter(Boolean).length, [verdicts]);
  const showInput = doc != null && (status === "ERROR" || !doc.extractedNumber);

  return (
    <div className="h-screen w-screen bg-black text-white grid grid-cols-[65vw_35vw] overflow-hidden select-none font-mono">
      {/* LEFT: source document */}
      <div className="border-r border-white/20 bg-black flex flex-col min-h-0">
        <div className="flex items-center justify-between px-6 pt-4 pb-3 shrink-0">
          <span className="text-[11px] tracking-[0.25em] text-white/50">{type} · SOURCE DOCUMENT</span>
          {doc && <span className="text-[11px] text-white/30">{doc.filename}</span>}
        </div>
        <div className="flex-1 min-h-0 px-6 pb-6">
          {doc ? (
            <DocViewer url={doc.imageUrl} filename={doc.filename} />
          ) : (
            <div className="h-full w-full border border-white/20 grid place-items-center text-white/30 text-xs tracking-widest">NO DOCUMENT</div>
          )}
        </div>
      </div>

      {/* RIGHT: terminal + particle core */}
      <div className="relative bg-panel flex flex-col">
        <div className="absolute inset-0 pointer-events-none">
          <Canvas camera={{ position: [0, 0, 6], fov: 50 }} dpr={[1, 2]} gl={{ antialias: true, alpha: true }} frameloop={paused ? "never" : "always"}>
            <ParticleCore status={status} />
          </Canvas>
        </div>

        <div className="relative z-10 flex flex-col h-full">
          <div className="flex items-center justify-between border-b border-white/20 px-6 py-3">
            <div className="flex gap-2 items-center">
              <button onClick={onHome} className="px-3 py-1 text-xs tracking-widest border border-white/20 text-white/50 hover:text-white">‹ HOME</button>
              {TYPES.map((t) => (
                <button key={t} onClick={() => setType(t)}
                  className={`px-3 py-1 text-xs tracking-widest border ${t === type ? "bg-clinical border-clinical text-white" : "border-white/20 text-white/50 hover:text-white"}`}>{t}</button>
              ))}
            </div>
            <div className="flex gap-2 text-xs">
              <input ref={fileRef} type="file" accept=".jpg,.jpeg,.png,.tif,.tiff,.bmp,.pdf" className="hidden" onChange={onFile} />
              <button onClick={() => fileRef.current?.click()} disabled={uploading}
                className={`px-3 py-1 border tracking-widest flex items-center gap-2 ${uploading ? "border-clinical text-clinical" : "border-white/20 hover:bg-white/10"}`}>
                <span className={uploading ? "inline-block animate-spin" : "inline-block"}>{uploading ? "↻" : "+"}</span>
                {uploading ? "OCR’ING…" : "UPLOAD"}
              </button>
              <button onClick={onRefresh} disabled={refreshing}
                className={`px-3 py-1 border tracking-widest flex items-center gap-2 ${refreshing ? "border-clinical text-clinical" : "border-white/20 hover:bg-white/10"}`}>
                <span className={refreshing ? "inline-block animate-spin" : "inline-block"}>↻</span>
                {refreshing ? "SYNCING…" : "REFRESH"}
              </button>
              <div className="relative">
                <button onClick={() => setExportOpen((o) => !o)} className="px-3 py-1 border border-white/20 tracking-widest hover:bg-white/10">EXPORT ▾</button>
                {exportOpen && (
                  <div className="absolute right-0 mt-1 border border-white/20 bg-black z-30">
                    <button onClick={() => { exportCsv(); setExportOpen(false); }}
                      className="block w-full text-left px-4 py-2 hover:bg-white/10 whitespace-nowrap tracking-widest">EXPORT LOCALLY ONLY</button>
                    <button onClick={async () => { exportCsv(); setExportOpen(false); await pushAll(); }}
                      className="block w-full text-left px-4 py-2 hover:bg-white/10 whitespace-nowrap tracking-widest">EXPORT &amp; PUSH TO SERVER</button>
                  </div>
                )}
              </div>
            </div>
          </div>

          {syncedAt && (
            <div className="flex items-center justify-between border-b border-white/10 px-6 py-1 text-[10px] tracking-widest text-white/35">
              <span>DB SYNC</span>
              <span className={syncMsg === "SYNC FAILED" ? "text-clinical" : ""}>{syncMsg} · {syncedAt}</span>
            </div>
          )}
          {uploadMsg && (
            <div className="flex items-center justify-between border-b border-white/10 px-6 py-1 text-[10px] tracking-widest text-white/35">
              <span>UPLOAD</span>
              <span className={uploadMsg.startsWith("FAILED") ? "text-clinical" : ""}>{uploadMsg}</span>
            </div>
          )}
          {pulse > 0 && (
            <div key={pulse} className="sync-sweep pointer-events-none absolute left-0 right-0 top-0 h-[2px] bg-clinical z-20" />
          )}

          {loading && <div className="flex-1 grid place-items-center text-white/40 text-sm tracking-widest">LOADING {type}…</div>}
          {error && <div className="flex-1 grid place-items-center text-clinical text-sm px-8 text-center">API ERROR · {error}</div>}
          {!loading && !error && !doc && <div className="flex-1 grid place-items-center text-white/40 text-sm tracking-widest">NO DATA FOR {type}</div>}

          {!loading && !error && doc && (
            <>
              <div className="px-6 pt-5">
                <div className="text-xs text-white/50">{doc.filename}</div>
                <div className={`mt-1 text-sm ${doc.isScrutinised ? "text-clinical" : "text-white/70"}`}>{doc.statusText.toUpperCase()}</div>
              </div>

              <div className="flex-1 flex items-center px-6">
                <div className="w-full">
                  <div className="text-[11px] uppercase tracking-[0.25em] text-white/40">{FIELD[type]}</div>
                  <div className={`mt-3 text-6xl leading-none break-all ${doc.extractedNumber ? "" : "text-white/30 text-2xl"}`}>
                    {doc.extractedNumber ?? "— NONE —"}
                  </div>
                  <div className="mt-3 text-[11px] text-white/30">
                    {status === "MATCH" ? "SEQUENCE LOCKED" : status === "ERROR" ? "MUTATION — RE-KEY REQUIRED" : "AWAITING VALIDATION"}
                  </div>
                </div>
              </div>

              <div className="border-t border-white/20 px-6 py-4">
                {showInput ? (
                  <div className="grid grid-cols-1 gap-2">
                    <input autoFocus value={draft} onChange={(e) => setDraft(e.target.value)} placeholder={`ENTER CORRECT ${FIELD[type].toUpperCase()}`}
                      className="bg-black border border-white/20 px-4 py-4 text-2xl text-white placeholder:text-white/30 focus:border-clinical" />
                    <div className="grid grid-cols-2 gap-2">
                      <button onClick={onSave} className="border border-white/20 py-4 text-sm tracking-widest hover:bg-clinical hover:border-clinical">SAVE &amp; NEXT</button>
                      <button onClick={() => { setStatus("IDLE"); record(doc.extractedNumber ? "" : "unreadable"); goto(cur + 1); }}
                        className="border border-white/20 py-4 text-sm tracking-widest hover:bg-white hover:text-black">{doc.extractedNumber ? "CANCEL" : "CAN'T READ"}</button>
                    </div>
                  </div>
                ) : (
                  <div className="grid grid-cols-2 gap-2">
                    <button onClick={onCorrect} className="border border-white/20 py-6 text-lg tracking-widest hover:bg-clinical hover:border-clinical transition-colors">CORRECT</button>
                    <button onClick={onWrong} className="border border-white/20 py-6 text-lg tracking-widest hover:bg-white hover:text-black transition-colors">WRONG</button>
                  </div>
                )}
              </div>

              {/* push to server */}
              <div className="flex items-center justify-between border-t border-white/20 px-6 py-2 text-xs">
                <span className={pushMsg.startsWith("FAILED") || pushMsg.startsWith("PUSH FAILED") ? "text-clinical" : "text-white/40"}>
                  {pushMsg || "SAVED LOCALLY — PUSH TO UPDATE THE SHEET"}
                </span>
                <button onClick={pushAll} disabled={pushing}
                  className={`px-3 py-1 border tracking-widest ${pushing ? "border-clinical text-clinical" : "border-white/20 hover:bg-clinical hover:border-clinical"}`}>
                  {pushing ? "PUSHING…" : "PUSH TO SERVER ↑"}
                </button>
              </div>

              <div className="flex items-center justify-between border-t border-white/20 px-6 py-3 text-xs">
                <button onClick={() => goto(cur - 1)} disabled={cur === 0}
                  className={`tracking-widest ${cur === 0 ? "invisible" : "text-white/50 hover:text-white"}`}>← PREV</button>
                <span className="text-white/50">{cur + 1} / {docs.length} · {reviewed} REVIEWED</span>
                <button onClick={() => goto(cur + 1)} disabled={cur >= docs.length - 1}
                  className={`tracking-widest ${cur >= docs.length - 1 ? "text-white/20" : "text-white/50 hover:text-white"}`}>NEXT →</button>
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
