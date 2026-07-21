export type DocType = "POD" | "PI" | "PO";

export type ReviewStatus = "IDLE" | "VALIDATING" | "MATCH" | "ERROR";

export interface DocumentData {
  id: string;
  type: DocType;
  filename: string;
  extractedNumber: string | null;
  /** 'YES' on record, 'NO' not on record, '' not checked / no number */
  in_db: "YES" | "NO" | "";
  statusText: string;
  isScrutinised: boolean;
  source: string;
  status: string;
  imageUrl: string;
}

export interface DocsResponse {
  type: DocType;
  total: number;
  docs: DocumentData[];
}

/** Reviewer verdict for one document. */
export type Verdict = "" | "correct" | "wrong" | "manual" | "unreadable";

export interface ReviewRecord {
  file: string;
  verdict: Verdict;
  correctNumber: string;
}

/** Current session, from /api/me. expiresAt = next 9 AM (unix seconds). */
export interface SessionInfo {
  authed: boolean;
  user?: string;
  admin?: boolean;
  expires_at?: number;
}

/** One queued upload (pending the next OCR session), from /api/uploads. */
export interface UploadRecord {
  user: string;
  type: DocType;
  file: string;
  at: string;
  status: string;
}

/** Per-type dashboard counts, from /api/progress. */
export interface ProgressInfo {
  user: string;
  expires_at: number;
  /** files = reviewed filename -> verdict, for hydration + resume. */
  types: Record<DocType, { reviewed: number; total: number; files?: Record<string, string> }>;
  /** the last doc the user acted on, for "continue where I left off". */
  last?: { type: DocType; file: string } | null;
}
