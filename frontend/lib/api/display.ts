/**
 * Public waiting-room display. `GET /display/{token}` needs no session: the
 * token in the URL is the credential (CONTRACTS-W2). It returns token labels
 * only, never names.
 */

import { API_BASE, ApiError, toApiError } from "./client";

export interface DisplayBoard {
  department: { name: string };
  now_serving: string[];
  next: string[];
  updated_at: string;
}

export async function getDisplayBoard(token: string, signal?: AbortSignal): Promise<DisplayBoard> {
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/display/${encodeURIComponent(token)}`, {
      headers: { Accept: "application/json" },
      credentials: "omit",
      cache: "no-store",
      signal,
    });
  } catch (err) {
    if ((err as Error)?.name === "AbortError") throw err;
    throw new ApiError(0, "network", "network");
  }
  if (!res.ok) throw await toApiError(res);
  return (await res.json()) as DisplayBoard;
}
