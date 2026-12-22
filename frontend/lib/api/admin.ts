import { apiJson } from "./client";
import type { AuditEntry, Role } from "./types";

/** Live today: `GET /audit/recent?limit=` (no patient content in the rows). */
export function getRecentAudit(limit = 100): Promise<{ entries: AuditEntry[] }> {
  return apiJson(`/audit/recent?limit=${limit}`);
}

export interface AdminUser {
  id: string;
  email: string;
  full_name: string | null;
  role: Role;
  is_active: boolean;
  mfa_enabled?: boolean;
  last_login_at?: string | null;
  created_at: string;
}

/** PENDING BACKEND: `GET /admin/users` (backend-security owns docs/api/auth-admin.md). */
export function listUsers(): Promise<AdminUser[]> {
  return apiJson<AdminUser[]>("/admin/users");
}

/** PENDING BACKEND: `POST /admin/users`. */
export function createUser(body: {
  email: string;
  full_name: string;
  role: Role;
}): Promise<AdminUser> {
  return apiJson<AdminUser>("/admin/users", { method: "POST", body });
}

/** PENDING BACKEND: `PATCH /admin/users/{id}` (role, is_active). */
export function updateUser(
  id: string,
  body: Partial<Pick<AdminUser, "role" | "is_active">>,
): Promise<AdminUser> {
  return apiJson<AdminUser>(`/admin/users/${encodeURIComponent(id)}`, {
    method: "PATCH",
    body,
  });
}
