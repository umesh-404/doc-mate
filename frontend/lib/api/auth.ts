import { apiJson } from "./client";
import type { SessionUser } from "./types";

interface LoginBody {
  email: string;
  password: string;
  totp_code?: string;
}

/**
 * Contract: POST /auth/login sets httpOnly cookies and returns {user}.
 * Responds 401 {detail:{code:"mfa_required"}} when a TOTP code is needed.
 */
export async function login(body: LoginBody): Promise<SessionUser> {
  const res = await apiJson<{ user?: SessionUser }>("/auth/login", {
    method: "POST",
    body,
    skipAuthRetry: true,
  });
  if (res?.user) return res.user;
  // Older backends return only a token body; the cookie contract is the
  // source of truth, so resolve the user from the session instead.
  return me();
}

export function me(): Promise<SessionUser> {
  return apiJson<SessionUser>("/auth/me");
}

export function logout(): Promise<void> {
  return apiJson<void>("/auth/logout", { method: "POST", skipAuthRetry: true });
}

export function changePassword(body: {
  current_password: string;
  new_password: string;
}): Promise<SessionUser> {
  return apiJson<SessionUser>("/auth/change-password", { method: "POST", body });
}

/** Starts enrolment. The API asks for the password again (re-authentication). */
export function mfaSetup(body: { password: string }): Promise<{ otpauth_uri: string; secret: string }> {
  return apiJson("/auth/mfa/setup", { method: "POST", body });
}

export function mfaVerify(body: { code: string }): Promise<SessionUser> {
  return apiJson<SessionUser>("/auth/mfa/verify", { method: "POST", body });
}
