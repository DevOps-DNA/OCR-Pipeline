import type { DocsResponse, DocType, SessionInfo, ProgressInfo, Verdict, UploadRecord } from "./types";

/** Queued uploads list (own, or everyone's if admin). */
export async function getUploads(): Promise<{ user: string; admin: boolean; uploads: UploadRecord[] }> {
  const res = await fetch("/api/uploads", { cache: "no-store" });
  if (!res.ok) throw new Error(`GET /api/uploads → ${res.status}`);
  return await res.json();
}

// ---- auth / session ----
export async function getMe(): Promise<SessionInfo> {
  const res = await fetch("/api/me", { cache: "no-store" });
  if (res.status === 401) return { authed: false };
  return (await res.json()) as SessionInfo;
}

export async function login(username: string, password: string): Promise<SessionInfo> {
  const res = await fetch("/api/login", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username, password }),
  });
  if (!res.ok) throw new Error("invalid credentials");
  return (await res.json()) as SessionInfo;
}

export async function logout(): Promise<void> {
  await fetch("/api/logout", { method: "POST" });
}

// ---- dashboard / progress ----
export async function getProgress(): Promise<ProgressInfo> {
  const res = await fetch("/api/progress", { cache: "no-store" });
  if (!res.ok) throw new Error(`GET /api/progress → ${res.status}`);
  return (await res.json()) as ProgressInfo;
}

export async function newSession(): Promise<void> {
  const res = await fetch("/api/session/new", { method: "POST" });
  if (!res.ok) throw new Error(`POST /api/session/new → ${res.status}`);
}

// ---- review actions ----
export async function recordVerdict(
  type: DocType, file: string, verdict: Verdict, number: string
): Promise<void> {
  await fetch("/api/verdict", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ type, file, verdict, number }),
  });
}

/** Explicit "Push to Server" — batch all new verdicts to the admin's Sheet. */
export async function pushToServer(): Promise<{ ok: boolean; pushed?: number; error?: string }> {
  const res = await fetch("/api/push", { method: "POST" });
  return await res.json();
}

// ---- admin ----
async function adminPost(path: string, body: object): Promise<{ ok?: boolean; error?: string; [k: string]: unknown }> {
  const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return await res.json().catch(() => ({ ok: res.ok }));
}
export const adminListUsers = async (): Promise<{ users: { username: string; admin: boolean }[] }> =>
  (await fetch("/api/admin/users", { cache: "no-store" })).json();
export const adminProgress = async (): Promise<{ totals: Record<string, number>; users: Record<string, Record<string, number>> }> =>
  (await fetch("/api/admin/progress", { cache: "no-store" })).json();
export const adminCreateUser = (username: string, password: string, admin: boolean) =>
  adminPost("/api/admin/user/create", { username, password, admin });
export const adminSetPassword = (username: string, password: string) =>
  adminPost("/api/admin/user/password", { username, password });
export const adminRename = (username: string, newUsername: string) =>
  adminPost("/api/admin/user/rename", { username, newUsername });
export const adminSetAdmin = (username: string, admin: boolean) =>
  adminPost("/api/admin/user/admin", { username, admin });
export const adminDeleteUser = (username: string) =>
  adminPost("/api/admin/user/delete", { username });
export const adminRunOcr = (mode: "cached" | "fresh") =>
  adminPost("/api/admin/run-ocr", { mode });
export const adminExportUrl = (type: DocType) => `/api/admin/export/${type}`;

// All paths are proxied to the Python server (prod/server.py) by vite.config.ts.
// In production, serve dist/ from a host that routes /api and /img to the backend.

export async function fetchDocs(type: DocType, signal?: AbortSignal): Promise<DocsResponse> {
  const res = await fetch(`/api/docs/${type}`, { signal, cache: "no-store" });
  if (!res.ok) throw new Error(`GET /api/docs/${type} → ${res.status}`);
  return (await res.json()) as DocsResponse;
}

/** Upload a new scan; the server QUEUES it for the next OCR session (no live OCR). */
export async function uploadDoc(
  type: DocType,
  file: File,
  signal?: AbortSignal
): Promise<{ ok?: boolean; queued?: boolean; message?: string; upload?: UploadRecord; error?: string }> {
  const fd = new FormData();
  fd.append("doc_type", type);
  fd.append("file", file);
  const res = await fetch("/api/upload", { method: "POST", body: fd, signal });
  if (!res.ok) throw new Error(`POST /api/upload → ${res.status}`);
  return await res.json();
}

/** Re-run the DB lookup against the (possibly updated) master sheet. */
export async function refreshValidation(
  type: DocType,
  signal?: AbortSignal
): Promise<{ rows: Record<string, "YES" | "NO" | "">; on: number; off: number; none: number }> {
  const res = await fetch(`/api/validate/${type}`, { signal, cache: "no-store" });
  if (!res.ok) throw new Error(`GET /api/validate/${type} → ${res.status}`);
  return await res.json();
}
