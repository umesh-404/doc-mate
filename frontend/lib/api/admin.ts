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
  token: string;
  url_path: string;
  expires_at: string;
  /**
   * TODO(contract): the contract revokes with `DELETE /display-tokens/{id}`
   * but does not list `id` in the create response. Read it when present.
   */
  id?: string;
}

export function createDisplayToken(departmentId: string): Promise<DisplayTokenCreated> {
  return apiJson<DisplayTokenCreated>(`/departments/${enc(departmentId)}/display-tokens`, { method: "POST" });
}

export function revokeDisplayToken(id: string): Promise<void> {
  return apiJson<void>(`/display-tokens/${enc(id)}`, { method: "DELETE" });
}

/* ---- summary feedback statistics (CONTRACTS-W2) ---- */

export interface FeedbackRow {
  id: string;
  created_at: string;
  kind: string;
  section_key: string;
  item_index: number | null;
  note: string | null;
}

export interface FeedbackStats {
  byKind: { key: string; count: number }[];
  bySection: { key: string; count: number }[];
  latest: FeedbackRow[];
}

/**
 * TODO(contract): CONTRACTS-W2 says `GET /admin/feedback?since=` returns
 * "aggregate counts by kind and by section, plus the latest 50" without
 * naming the keys. This reads `by_kind`/`by_section` (or `kinds`/`sections`)
 * as either a `{key: count}` map or a `[{kind|section_key|key, count}]` list,
 * and `latest`/`recent`/`items` for the rows. Confirm against the API agent's
 * schema at merge and narrow this.
 */
export function normaliseFeedbackStats(raw: unknown): FeedbackStats {
  const obj = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const counts = (v: unknown, keyNames: string[]): { key: string; count: number }[] => {
    if (Array.isArray(v)) {
      return v
        .map((r) => {
          const row = (r ?? {}) as Record<string, unknown>;
          const key = keyNames.map((k) => row[k]).find((x) => typeof x === "string") as string | undefined;
          const count = Number(row.count ?? row.n ?? 0);
          return key ? { key, count: Number.isFinite(count) ? count : 0 } : null;
        })
        .filter((x): x is { key: string; count: number } => x !== null);
    }
    if (v && typeof v === "object") {
      return Object.entries(v as Record<string, unknown>).map(([key, c]) => ({ key, count: Number(c) || 0 }));
    }
    return [];
  };
  const latestRaw = (obj.latest ?? obj.recent ?? obj.items ?? []) as unknown;
  return {
    byKind: counts(obj.by_kind ?? obj.kinds, ["kind", "key"]),
    bySection: counts(obj.by_section ?? obj.sections, ["section_key", "section", "key"]),
    latest: Array.isArray(latestRaw) ? (latestRaw as FeedbackRow[]) : [],
  };
}

export async function getFeedbackStats(since?: string): Promise<FeedbackStats> {
  const raw = await apiJson<unknown>(`/admin/feedback${since ? `?since=${enc(since)}` : ""}`);
  return normaliseFeedbackStats(raw);
}
