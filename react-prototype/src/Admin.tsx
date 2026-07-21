import { useCallback, useEffect, useState } from "react";
import {
  adminListUsers, adminProgress, adminCreateUser, adminSetPassword, adminRename,
  adminSetAdmin, adminDeleteUser, adminRunOcr, adminExportUrl, getUploads, logout,
} from "./api";
import type { DocType, UploadRecord } from "./types";

const TYPES: DocType[] = ["POD", "PI", "PO"];

export function Admin({ me, onReview, onLoggedOut }: { me: string; onReview: () => void; onLoggedOut: () => void }) {
  const [users, setUsers] = useState<{ username: string; admin: boolean }[]>([]);
  const [prog, setProg] = useState<{ totals: Record<string, number>; users: Record<string, Record<string, number>> } | null>(null);
  const [ups, setUps] = useState<UploadRecord[]>([]);
  const [msg, setMsg] = useState("");
  const [nu, setNu] = useState(""); const [np, setNp] = useState(""); const [na, setNa] = useState(false);
  const [ocrBusy, setOcrBusy] = useState(false);

  const load = useCallback(() => {
    adminListUsers().then((r) => setUsers(r.users)).catch(() => {});
    adminProgress().then(setProg).catch(() => {});
    getUploads().then((r) => setUps(r.uploads)).catch(() => {});
  }, []);
  useEffect(() => { load(); }, [load]);

  // in-app modal (replaces window.prompt / window.confirm)
  const [modal, setModal] = useState<null | {
    title: string; input: boolean; value: string; placeholder?: string;
    danger?: boolean; onOk: (v: string) => void;
  }>(null);
  const ask = (title: string, onOk: (v: string) => void, placeholder = "") =>
    setModal({ title, input: true, value: "", placeholder, onOk });
  const confirmBox = (title: string, onOk: () => void, danger = false) =>
    setModal({ title, input: false, value: "", danger, onOk: () => onOk() });
  const closeModal = () => setModal(null);
  const submitModal = () => { const m = modal; setModal(null); if (m) m.onOk(m.value); };

  const flash = (m: string) => { setMsg(m); window.setTimeout(() => setMsg(""), 3000); };

  const create = async () => {
    if (!nu.trim() || !np) return;
    const r = await adminCreateUser(nu.trim(), np, na);
    flash(r.ok ? `CREATED ${nu}` : `FAILED · ${r.error || ""}`);
    setNu(""); setNp(""); setNa(false); load();
  };
  const chgPass = (u: string) => ask(`New password for ${u}`, async (p) => {
    if (!p) return;
    flash((await adminSetPassword(u, p)).ok ? `PASSWORD CHANGED · ${u}` : "FAILED");
  }, "new password");
  const rename = (u: string) => ask(`Rename ${u} to`, async (n) => {
    n = n.trim(); if (!n) return;
    const r = await adminRename(u, n);
    flash(r.ok ? `RENAMED ${u}→${n}` : `FAILED · ${r.error || "name taken?"}`); load();
  }, "new username");
  const toggleAdmin = async (u: string, cur: boolean) => {
    const r = await adminSetAdmin(u, !cur);
    flash(r.ok ? `${u} admin=${!cur}` : `FAILED · ${r.error || ""}`); load();
  };
  const doLogout = async () => { await logout(); onLoggedOut(); };
  const del = (u: string) => confirmBox(`Delete user ${u}? This cannot be undone.`, async () => {
    const r = await adminDeleteUser(u);
    flash(r.ok ? `DELETED ${u}` : `FAILED · ${r.error || ""}`); load();
  }, true);
  const doRunOcr = async (mode: "cached" | "fresh") => {
    setOcrBusy(true);
    const r = await adminRunOcr(mode);
    setOcrBusy(false);
    flash(r.ok ? `OCR ${mode.toUpperCase()} STARTED` : `FAILED · ${r.error || ""}`);
  };
  const runOcr = (mode: "cached" | "fresh") => {
    if (mode === "fresh")
      confirmBox("FRESH run re-OCRs EVERYTHING (slow + a full 16GB run). Continue?", () => doRunOcr("fresh"), true);
    else doRunOcr("cached");
  };

  const H = ({ children }: { children: React.ReactNode }) =>
    <div className="text-[11px] tracking-[0.25em] text-white/40 mb-3">{children}</div>;

  return (
    <div className="min-h-screen w-screen bg-black text-white font-mono">
      <div className="flex items-center justify-between border-b border-white/20 px-8 py-4 sticky top-0 bg-black z-10">
        <div>
          <div className="text-[11px] tracking-[0.3em] text-white/40">DN ASSOCIATES · ADMIN</div>
          <div className="text-lg tracking-wide mt-0.5">Signed in as {me}</div>
        </div>
        <div className="flex gap-3 items-center">
          {msg && <span className={`text-xs tracking-widest ${msg.startsWith("FAILED") ? "text-clinical" : "text-white/60"}`}>{msg}</span>}
          <button onClick={onReview} className="text-xs tracking-widest border border-white/20 px-3 py-1 hover:bg-white/10">REVIEW ›</button>
          <button onClick={doLogout} className="text-xs tracking-widest border border-white/20 px-3 py-1 hover:bg-white/10">LOG OUT</button>
        </div>
      </div>

      <div className="p-8 grid grid-cols-2 gap-8">
        {/* RUN OCR */}
        <section className="border border-white/15 p-5">
          <H>DAILY OCR — RUN NOW</H>
          <div className="text-xs text-white/50 mb-4">Cached = only new uploads OCR (fast/cheap). Fresh = re-OCR everything. The 09:00 scheduler runs CACHED.</div>
          <div className="flex gap-3">
            <button onClick={() => runOcr("cached")} disabled={ocrBusy}
              className="px-4 py-3 text-sm tracking-widest border border-white/20 hover:bg-clinical hover:border-clinical disabled:opacity-40">
              {ocrBusy ? "…" : "RUN CACHED"}
            </button>
            <button onClick={() => runOcr("fresh")} disabled={ocrBusy}
              className="px-4 py-3 text-sm tracking-widest border border-white/20 hover:bg-white hover:text-black disabled:opacity-40">
              RUN FRESH
            </button>
          </div>
        </section>

        {/* EXPORTS */}
        <section className="border border-white/15 p-5">
          <H>EXPORTS — OCR RESULTS (CSV)</H>
          <div className="flex gap-3 flex-wrap">
            {TYPES.map((t) => (
              <a key={t} href={adminExportUrl(t)} download
                className="px-4 py-3 text-sm tracking-widest border border-white/20 hover:bg-white/10">
                {t}.csv ↓
              </a>
            ))}
          </div>
          <div className="text-xs text-white/40 mt-4">Reviewer verdicts + uploads live in the Google Sheet (Reviews / Uploads tabs).</div>
        </section>

        {/* USERS */}
        <section className="border border-white/15 p-5 col-span-2">
          <H>USERS — CREATE / MODIFY / REMOVE</H>
          <div className="text-xs text-white/40 mb-4">At least one admin must always exist — the last admin can't be removed or demoted.</div>
          <div className="flex gap-2 mb-5 items-center flex-wrap">
            <input value={nu} onChange={(e) => setNu(e.target.value)} placeholder="USERNAME"
              className="bg-black border border-white/20 px-3 py-2 text-sm focus:border-clinical outline-none" />
            <input value={np} onChange={(e) => setNp(e.target.value)} placeholder="PASSWORD" type="text"
              className="bg-black border border-white/20 px-3 py-2 text-sm focus:border-clinical outline-none" />
            <label className="text-xs tracking-widest flex items-center gap-2 px-2">
              <input type="checkbox" checked={na} onChange={(e) => setNa(e.target.checked)} /> ADMIN
            </label>
            <button onClick={create} className="px-4 py-2 text-sm tracking-widest border border-white/20 hover:bg-clinical hover:border-clinical">+ CREATE</button>
          </div>
          <div className="border border-white/10">
            {users.map((u) => (
              <div key={u.username} className="flex items-center justify-between px-3 py-2 border-b border-white/5 text-sm">
                <span>{u.username} {u.admin && <span className="text-clinical text-xs tracking-widest">· ADMIN</span>}</span>
                <div className="flex gap-2 text-xs">
                  <button onClick={() => chgPass(u.username)} className="border border-white/15 px-2 py-1 hover:bg-white/10">PASSWORD</button>
                  <button onClick={() => rename(u.username)} className="border border-white/15 px-2 py-1 hover:bg-white/10">RENAME</button>
                  <button onClick={() => toggleAdmin(u.username, u.admin)} className="border border-white/15 px-2 py-1 hover:bg-white/10">{u.admin ? "UNADMIN" : "MAKE ADMIN"}</button>
                  <button onClick={() => del(u.username)} disabled={u.username === me}
                    className={`border px-2 py-1 ${u.username === me ? "border-white/5 text-white/20" : "border-clinical/40 text-clinical hover:bg-clinical hover:text-white"}`}>DELETE</button>
                </div>
              </div>
            ))}
          </div>
        </section>

        {/* PER-USER PROGRESS */}
        <section className="border border-white/15 p-5">
          <H>REVIEW PROGRESS — BY USER (TODAY)</H>
          <div className="text-xs">
            <div className="flex justify-between text-white/40 px-1 pb-2">
              <span>USER</span><span>POD · PI · PO (reviewed)</span>
            </div>
            {prog && Object.entries(prog.users).map(([u, c]) => (
              <div key={u} className="flex justify-between px-1 py-1 border-t border-white/5">
                <span className="text-white/70">{u}</span>
                <span className="text-white/60">
                  {c.POD}/{prog.totals.POD} · {c.PI}/{prog.totals.PI} · {c.PO}/{prog.totals.PO}
                </span>
              </div>
            ))}
          </div>
        </section>

        {/* UPLOADS PENDING */}
        <section className="border border-white/15 p-5">
          <H>UPLOADS — PENDING NEXT OCR ({ups.length})</H>
          <div className="max-h-64 overflow-auto text-xs">
            {ups.length === 0 ? <div className="text-white/25 tracking-widest">NONE</div> :
              ups.slice().reverse().map((u, i) => (
                <div key={i} className="flex justify-between px-1 py-1 border-t border-white/5">
                  <span className="text-white/70 truncate"><span className="text-clinical">{u.type}</span> {u.file}</span>
                  <span className="text-white/30 ml-2 whitespace-nowrap">{u.user} · {u.status}</span>
                </div>
              ))}
          </div>
        </section>
      </div>

      {/* in-app modal — replaces native prompt/confirm */}
      {modal && (
        <div className="fixed inset-0 bg-black/70 grid place-items-center z-50" onClick={closeModal}>
          <div className="border border-white/20 bg-black p-6 w-[400px]" onClick={(e) => e.stopPropagation()}>
            <div className="text-sm tracking-wide mb-4">{modal.title}</div>
            {modal.input && (
              <input
                autoFocus value={modal.value} placeholder={modal.placeholder}
                onChange={(e) => setModal({ ...modal, value: e.target.value })}
                onKeyDown={(e) => { if (e.key === "Enter") submitModal(); if (e.key === "Escape") closeModal(); }}
                className="w-full bg-black border border-white/20 px-3 py-2 text-sm text-white placeholder:text-white/30 focus:border-clinical outline-none mb-4"
              />
            )}
            <div className="flex justify-end gap-2 text-xs">
              <button onClick={closeModal} className="border border-white/20 px-4 py-2 tracking-widest hover:bg-white/10">CANCEL</button>
              <button onClick={submitModal}
                className={`border px-4 py-2 tracking-widest ${modal.danger ? "border-clinical text-clinical hover:bg-clinical hover:text-white" : "border-white/20 hover:bg-clinical hover:border-clinical"}`}>
                OK
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
