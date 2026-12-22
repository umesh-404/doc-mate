import { beforeEach, describe, expect, it } from "vitest";
import { hydrateCache, writeCache } from "@/lib/offline/cache";
import { _resetMemoryKey, createSessionKey, destroySessionKey, openJSON, sealJSON } from "@/lib/offline/crypto";
import { CACHE_TTL_MS, idbGetAll, type CacheRecord } from "@/lib/offline/db";
import { QueryClient } from "@tanstack/react-query";

describe("offline encryption", () => {
  beforeEach(async () => {
    await destroySessionKey();
    _resetMemoryKey();
  });

  it("round-trips JSON with a non-extractable AES-GCM key and a fresh IV each time", async () => {
    const key = await createSessionKey();
    expect(key.extractable).toBe(false);
    expect(key.algorithm.name).toBe("AES-GCM");
    const a = await sealJSON(key, { name: "Ravi" });
    const b = await sealJSON(key, { name: "Ravi" });
    expect(a.iv).not.toEqual(b.iv);
    expect(await openJSON(key, a)).toEqual({ name: "Ravi" });
  });

  it("stores no plaintext in IndexedDB and drops records after the key is destroyed", async () => {
    await createSessionKey();
    await writeCache(["patient", "p1"], { full_name: "Lakshmi Narayanan" });
    const raw = await idbGetAll<CacheRecord>("cache");
    expect(raw).toHaveLength(1);
    expect(JSON.stringify(raw)).not.toContain("Lakshmi");

    const qc = new QueryClient();
    await hydrateCache(qc);
    expect(qc.getQueryData(["patient", "p1"])).toEqual({ full_name: "Lakshmi Narayanan" });

    await destroySessionKey();
    _resetMemoryKey();
    const qc2 = new QueryClient();
    await hydrateCache(qc2);
    expect(qc2.getQueryData(["patient", "p1"])).toBeUndefined();
  });

  it("expires records past the TTL", async () => {
    await createSessionKey();
    await writeCache(["patient", "p2"], { full_name: "X" });
    const qc = new QueryClient();
    await hydrateCache(qc, Date.now() + CACHE_TTL_MS + 1000);
    expect(qc.getQueryData(["patient", "p2"])).toBeUndefined();
  });

  it("skips caching when there is no session key", async () => {
    await writeCache(["patient", "p3"], { full_name: "Y" });
    const raw = await idbGetAll<CacheRecord>("cache");
    expect(raw.find((r) => r.key.includes("p3"))).toBeUndefined();
  });
});
