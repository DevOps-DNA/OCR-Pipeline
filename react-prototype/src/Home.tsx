import { useCallback, useEffect, useRef, useState } from "react";
import { getProgress, uploadDoc, newSession, logout, getUploads } from "./api";
import type { DocType, ProgressInfo, UploadRecord } from "./types";

const TYPES: DocType[] = ["POD", "PI", "PO"];

function useCountdown(expiresAt: number | undefined) {
  const [left, setLeft] = useState("");
  useEffect(() => {
    if (!expiresAt) return;
    const tick = () => {
      const s = Math.max(0, expiresAt - Math.floor(Date.now() / 1000));
      const h = String(Math.floor(s / 3600)).padStart(2, "0");
      const m = String(Math.floor((s % 3600) / 60)).padStart(2, "0");
      const ss = String(s % 60).padStart(2, "0");
      setLeft(`${h}:${m}:${ss}`);
    };
    tick();
    const id = window.setInterval(tick, 1000);
    return () => window.clearInterval(id);
  }, [expiresAt]);
  return left;
}

export function Home({
  user, admin, onContinue, onAdmin, onLoggedOut,
}: {
  user: string;
  admin: boolean;
  onContinue: () => void;
  onAdmin: () => void;
  onLoggedOut: () => void;
}) {
  const [prog, setProg] = useState<ProgressInfo | null>(null);
  const [ups, setUps] = useState<UploadRecord[]>([]);
  const [upType, setUpType] = useState<DocType>("POD");
  const [uploading, setUploading] = useState(false);
  const [upMsg, setUpMsg] = useState("");
  const fileRef = useRef<HTMLInputElement | null>(null);
  const left = useCountdown(prog?.expires_at);

  const load = useCallback(() => {
    getProgress().then(setProg).catch(() => setProg(null));
    getUploads().then((r) => setUps(r.uploads)).catch(() => setUps([]));
  }, []);
  useEffect(() => { load(); }, [load]);

  const onFile = useCallback(async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = "";
    if (!file) return;
    setUploading(true);
    setUpMsg(`OCR’ING ${file.name}…`);
    try {
      const r = await uploadDoc(upType, file);
      setUpMsg(r.queued ? `✓ ${r.message}` : `FAILED · ${r.error || "unknown error"}`);
      load();
    } catch (err) {
      setUpMsg(`FAILED · ${String((err as Error).message || err)}`);
    } finally {
      setUploading(false);
    }
  }, [upType, load]);

  const startNew = useCallback(async () => {
    await newSession();
    onContinue();
  }, [onContinue]);

  const doLogout = useCallback(async () => { await logout(); onLoggedOut(); }, [onLoggedOut]);

  return (
    <div className="h-screen w-screen bg-black text-white font-mono select-none flex flex-col">
      {/* header */}
      <div className="flex items-center justify-between border-b border-white/20 px-8 py-4">
        <div>
          <div className="text-[11px] tracking-[0.3em] text-white/40">DN ASSOCIATES · REVIEW CONSOLE</div>
          <div className="text-lg tracking-wide mt-0.5">Welcome, {user}</div>
        </div>
        <div className="flex gap-3">
          {admin && (
            <button onClick={onAdmin} className="text-xs tracking-widest border border-clinical text-clinical px-3 py-1 hover:bg-clinical hover:text-white">
              ADMIN
            </button>
          )}
          <button onClick={doLogout} className="text-xs tracking-widest border border-white/20 px-3 py-1 hover:bg-white/10">
            LOG OUT
          </button>
        </div>
      </div>

      {/* main: upload left / dashboard right */}
      <div className="flex-1 grid grid-cols-[40vw_60vw] min-h-0">
        {/* LEFT — intake / upload */}
        <div className="border-r border-white/20 p-8 flex flex-col">
          <div className="text-[11px] tracking-[0.25em] text-white/40">INTAKE — UPLOAD NEW DOCUMENT</div>
          <div className="mt-6 flex gap-2">
            {TYPES.map((t) => (
              <button key={t} onClick={() => setUpType(t)}
                className={`px-4 py-2 text-xs tracking-widest border ${t === upType ? "bg-clinical border-clinical" : "border-white/20 text-white/50 hover:text-white"}`}>
                {t}
              </button>
            ))}
          </div>
          <input ref={fileRef} type="file" accept=".jpg,.jpeg,.png,.tif,.tiff,.bmp,.pdf" className="hidden" onChange={onFile} />
          <button onClick={() => fileRef.current?.click()} disabled={uploading}
            className={`mt-4 w-full py-10 text-lg tracking-[0.2em] border-2 border-dashed ${uploading ? "border-clinical text-clinical" : "border-white/25 hover:border-clinical hover:text-clinical"}`}>
            {uploading ? "OCR’ING…" : `+ UPLOAD ${upType}`}
          </button>
          {upMsg && <div className={`mt-3 text-xs tracking-widest ${upMsg.startsWith("FAILED") ? "text-clinical" : "text-white/60"}`}>{upMsg}</div>}

          {/* queued uploads — your own, or everyone's if admin */}
          <div className="mt-8 flex-1 min-h-0 flex flex-col">
            <div className="text-[11px] tracking-[0.25em] text-white/40">
              {admin ? "ALL UPLOADS — PENDING NEXT OCR (ADMIN)" : "YOUR UPLOADS — PENDING NEXT OCR"}
            </div>
            <div className="mt-3 flex-1 min-h-0 overflow-auto border border-white/10">
              {ups.length === 0 ? (
                <div className="p-3 text-xs text-white/25 tracking-widest">NONE YET</div>
              ) : (
                ups.slice().reverse().map((u, i) => (
                  <div key={i} className="flex items-center justify-between px-3 py-2 border-b border-white/5 text-xs">
                    <span className="text-white/70 truncate">
                      <span className="text-clinical">{u.type}</span> · {u.file}
                      {admin && <span className="text-white/35"> · {u.user}</span>}
                    </span>
                    <span className="text-white/30 whitespace-nowrap ml-3">{u.status}</span>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>

        {/* RIGHT — dashboard */}
        <div className="p-8 flex flex-col">
          <div className="text-[11px] tracking-[0.25em] text-white/40">THIS SESSION — REVIEW PROGRESS</div>
          <div className="mt-6 space-y-5">
            {TYPES.map((t) => {
              const r = prog?.types?.[t];
              const reviewed = r?.reviewed ?? 0;
              const total = r?.total ?? 0;
              const pct = total ? Math.round((reviewed / total) * 100) : 0;
              return (
                <div key={t}>
                  <div className="flex justify-between text-sm">
                    <span className="tracking-widest">{t}</span>
                    <span className="text-white/60">{reviewed}/{total} reviewed</span>
                  </div>
                  <div className="mt-1 h-2 bg-white/10">
                    <div className="h-full bg-clinical" style={{ width: `${pct}%` }} />
                  </div>
                </div>
              );
            })}
          </div>

          <div className="mt-auto">
            <div className="text-[11px] tracking-[0.25em] text-white/40">SESSION VALID FOR</div>
            <div className="text-4xl tracking-widest tabular-nums mt-1">{left || "--:--:--"}</div>
            <div className="text-[10px] tracking-widest text-white/25 mt-1">RESETS DAILY AT 09:00</div>

            <div className="mt-6 grid grid-cols-2 gap-3">
              <button onClick={onContinue}
                className="py-5 text-sm tracking-[0.2em] border border-white/20 hover:bg-clinical hover:border-clinical">
                CONTINUE REVIEWING
              </button>
              <button onClick={startNew}
                className="py-5 text-sm tracking-[0.2em] border border-white/20 hover:bg-white hover:text-black">
                START NEW SESSION
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
