import { afterEach, describe, expect, it, vi } from "vitest";
import { apiJson, ApiError, onSessionExpired } from "@/lib/api/client";

function json(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

describe("api client", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    document.cookie = "dm_csrf=; Max-Age=0; Path=/";
  });

  it("sends same-origin requests to /api with the CSRF header on writes only", async () => {
    document.cookie = "dm_csrf=tok123; Path=/";
    const fetchMock = vi.fn(async () => json(200, { ok: true }));
    vi.stubGlobal("fetch", fetchMock);
    await apiJson("/patients");
    await apiJson("/patients", { method: "POST", body: { full_name: "A" } });
    const [getUrl, getInit] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    const [, postInit] = fetchMock.mock.calls[1] as unknown as [string, RequestInit];
    expect(getUrl).toBe("/api/patients");
    expect(getInit.credentials).toBe("same-origin");
    expect(new Headers(getInit.headers).get("X-CSRF-Token")).toBeNull();
    expect(new Headers(postInit.headers).get("X-CSRF-Token")).toBe("tok123");
  });

  it("refreshes once on 401 and retries the request", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(401, { detail: { code: "token_expired", message: "expired" } }))
      .mockResolvedValueOnce(json(200, {}))
      .mockResolvedValueOnce(json(200, [{ id: "p1" }]));
    vi.stubGlobal("fetch", fetchMock);
    await expect(apiJson("/patients")).resolves.toEqual([{ id: "p1" }]);
    expect((fetchMock.mock.calls[1] as unknown as [string])[0]).toBe("/api/auth/refresh");
  });

  it("signals session expiry when the refresh fails", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(json(401, { detail: "Not authenticated" }))
      .mockResolvedValueOnce(json(401, {}))
      .mockResolvedValue(json(401, { detail: "Not authenticated" }));
    vi.stubGlobal("fetch", fetchMock);
    const expired = vi.fn();
    const off = onSessionExpired(expired);
    await expect(apiJson("/patients")).rejects.toBeInstanceOf(ApiError);
    expect(expired).toHaveBeenCalledTimes(1);
    off();
  });

  it("passes mfa_required through without refreshing", async () => {
    const fetchMock = vi.fn().mockResolvedValue(json(401, { detail: { code: "mfa_required", message: "code needed" } }));
    vi.stubGlobal("fetch", fetchMock);
    await expect(apiJson("/auth/login", { method: "POST", body: {} })).rejects.toMatchObject({ code: "mfa_required" });
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it.each(["invalid_credentials", "mfa_invalid"])("does not refresh or expire the session on %s", async (code) => {
    const fetchMock = vi.fn().mockResolvedValue(json(401, { detail: { code, message: "wrong" } }));
    vi.stubGlobal("fetch", fetchMock);
    const expired = vi.fn();
    const off = onSessionExpired(expired);
    await expect(apiJson("/auth/mfa/setup", { method: "POST", body: { password: "x" } })).rejects.toMatchObject({ code });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(expired).not.toHaveBeenCalled();
    off();
  });

  it("reports missing endpoints distinctly from other 404s and network failures", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json(404, { detail: "Not Found" })));
    await expect(apiJson("/queue")).rejects.toMatchObject({ isMissingEndpoint: true });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(json(404, { detail: "Patient not found" })));
    await expect(apiJson("/patients/x")).rejects.toMatchObject({ isMissingEndpoint: false, status: 404 });
    vi.stubGlobal("fetch", vi.fn().mockRejectedValueOnce(new TypeError("Failed to fetch")));
    await expect(apiJson("/patients")).rejects.toMatchObject({ isNetwork: true });
  });
});
