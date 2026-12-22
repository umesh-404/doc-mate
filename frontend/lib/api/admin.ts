import { apiJson } from "./client";
import type { AuditEntry, Role } from "./types";

const enc = encodeURIComponent;

/** `GET /audit/recent?limit=` (no patient content in the rows). */
export function getRecentAudit(limit = 100): Promise<{ entries: AuditEntry[] }> {
  return apiJson(`/audit/recent?limit=${limit}`);
}

/** backend/app/schemas/user.py AdminUserRead. */
export interface AdminUser {
  id: string;
  email: string;
  full_name: string | null;
  role: Role;
  is_active: boolean;
  created_at: string;
  must_change_password: boolean;
  mfa_enabled: boolean;
  failed_login_count: number;
  locked_until: string | null;
  last_login_at: string | null;
  deactivated_at: string | null;
}

export interface WithTemporaryPassword {
  user: AdminUser;
  /** Shown once. The user must change it at first sign-in. */
  temporary_password: string;
}

export function listUsers(): Promise<AdminUser[]> {
  return apiJson<AdminUser[]>("/admin/users");
}

export function createUser(body: { email: string; full_name: string; role: Role }): Promise<WithTemporaryPassword> {
  return apiJson<WithTemporaryPassword>("/admin/users", { method: "POST", body });
}

export type UserAction = "deactivate" | "reactivate" | "unlock" | "reset-mfa";

export function userAction(id: string, action: UserAction): Promise<AdminUser> {
  return apiJson<AdminUser>(`/admin/users/${enc(id)}/${action}`, { method: "POST" });
}

export function resetPassword(id: string): Promise<WithTemporaryPassword> {
  return apiJson<WithTemporaryPassword>(`/admin/users/${enc(id)}/reset-password`, { method: "POST" });
}

export function changeRole(id: string, role: Role): Promise<AdminUser> {
  return apiJson<AdminUser>(`/admin/users/${enc(id)}/role`, { method: "POST", body: { role } });
}

/** `GET /admin/audit/verify`: recomputes the hash chain. */
export interface AuditVerifyResult {
  ok: boolean;
  checked: number;
  total_rows: number;
  first_bad_seq?: number | null;
  problem?: string | null;
}

export function verifyAuditChain(): Promise<AuditVerifyResult> {
  return apiJson<AuditVerifyResult>("/admin/audit/verify");
}

/* ---- waiting-room display tokens (CONTRACTS-W2) ---- */

export interface DisplayTokenCreated {
  id: string;
  token: string;
  url_path: string;
  expires_at: string;
  label: string | null;
}

/** A listed link never carries its token (only its hash is stored). */
export interface DisplayTokenRow {
  id: string;
  department_id: string;
  label: string | null;
  created_at: string;
  expires_at: string;
  revoked_at: string | null;
  active: boolean;
}

export function createDisplayToken(
  departmentId: string,
  body: { label?: string | null; expires_in_days?: number } = {},
): Promise<DisplayTokenCreated> {
  return apiJson<DisplayTokenCreated>(`/departments/${enc(departmentId)}/display-tokens`, { method: "POST", body });
}

export function listDisplayTokens(departmentId: string): Promise<DisplayTokenRow[]> {
  return apiJson<DisplayTokenRow[]>(`/departments/${enc(departmentId)}/display-tokens`);
}

export function revokeDisplayToken(id: string): Promise<void> {
  return apiJson<void>(`/display-tokens/${enc(id)}`, { method: "DELETE" });
}

/* ---- summary feedback statistics (CONTRACTS-W2) ---- */

/**
 * One feedback row as the admin report lists it. Admin is not a clinical
 * role, so the API sends no note text and no patient identifiers, only
 * whether a note exists.
 */
export interface FeedbackRow {
  id: string;
  created_at: string;
  summary_id?: string;
  facility_id?: string | null;
  kind: string;
  section_key: string;
  item_index: number | null;
  has_note: boolean;
}

export interface FeedbackStats {
  total: number;
  byKind: { key: string; count: number }[];
  bySection: { key: string; count: number }[];
  latest: FeedbackRow[];
}

/**
 * `GET /admin/feedback` (docs/api/clinical.md): `by_kind` is a `{kind: n}`
 * map; `by_section` is a list of `{section_key, total, by_kind}`.
 */
export function normaliseFeedbackStats(raw: unknown): FeedbackStats {
  const obj = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const byKindRaw = (obj.by_kind ?? {}) as Record<string, unknown>;
  const byKind = Object.entries(byKindRaw).map(([key, n]) => ({ key, count: Number(n) || 0 }));
  const bySection = (Array.isArray(obj.by_section) ? obj.by_section : [])
    .map((r) => r as { section_key?: unknown; total?: unknown })
    .filter((r) => typeof r.section_key === "string")
    .map((r) => ({ key: r.section_key as string, count: Number(r.total) || 0 }));
  const latest = (Array.isArray(obj.latest) ? obj.latest : []) as FeedbackRow[];
  const total = typeof obj.total === "number" ? obj.total : byKind.reduce((a, r) => a + r.count, 0);
  return { total, byKind, bySection, latest };
}

export async function getFeedbackStats(since?: string): Promise<FeedbackStats> {
  const raw = await apiJson<unknown>(`/admin/feedback${since ? `?since=${enc(since)}` : ""}`);
  return normaliseFeedbackStats(raw);
}
