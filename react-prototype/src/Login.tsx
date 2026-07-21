import { useState } from "react";
import { login } from "./api";
import type { SessionInfo } from "./types";

/** First screen — nothing else is reachable until a valid session exists. */
export function Login({ onLogin }: { onLogin: (s: SessionInfo) => void }) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setErr("");
    try {
      const s = await login(username.trim(), password);
      onLogin(s);
    } catch {
      setErr("INVALID CREDENTIALS");
      setPassword("");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="h-screen w-screen bg-black text-white grid place-items-center font-mono select-none">
      <form onSubmit={submit} className="w-[360px] border border-white/20 p-8">
        <div className="text-[11px] tracking-[0.3em] text-white/40">DN ASSOCIATES</div>
        <div className="mt-1 text-2xl tracking-wide">REVIEW CONSOLE</div>
        <div className="mt-8 space-y-3">
          <input
            autoFocus value={username} onChange={(e) => setUsername(e.target.value)}
            placeholder="USERNAME"
            className="w-full bg-black border border-white/20 px-4 py-3 text-sm text-white placeholder:text-white/30 focus:border-clinical outline-none tracking-widest"
          />
          <input
            type="password" value={password} onChange={(e) => setPassword(e.target.value)}
            placeholder="PASSWORD"
            className="w-full bg-black border border-white/20 px-4 py-3 text-sm text-white placeholder:text-white/30 focus:border-clinical outline-none tracking-widest"
          />
        </div>
        {err && <div className="mt-4 text-clinical text-xs tracking-widest">{err}</div>}
        <button
          type="submit" disabled={busy || !username || !password}
          className={`mt-6 w-full py-3 text-sm tracking-[0.25em] border ${
            busy ? "border-clinical text-clinical" : "border-white/20 hover:bg-clinical hover:border-clinical"
          } disabled:opacity-40`}
        >
          {busy ? "AUTHENTICATING…" : "START SESSION"}
        </button>
        <div className="mt-6 text-[10px] tracking-widest text-white/25">
          SESSIONS EXPIRE DAILY AT 09:00
        </div>
      </form>
    </div>
  );
}
