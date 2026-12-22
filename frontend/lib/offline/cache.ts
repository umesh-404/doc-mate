/**
 * Encrypted offline read-cache for TanStack Query results.
 *
 * Only an allow-list of query roots is mirrored. Each record is sealed with
 * the session key and stamped with fetchedAt; hydration drops anything past
 * the TTL or anything that no longer decrypts (key rotated or destroyed).
 */

import type { QueryClient, QueryKey } from "@tanstack/react-query";
import { getSessionKey, openJSON, sealJSON } from "./crypto";
import { CACHE_TTL_MS, idbClear, idbDelete, idbGetAll, idbPut, type CacheRecord } from "./db";

const CACHEABLE_ROOTS = new Set([
  "patients",
  "patient",
  "documents",
  "document",
  "summary",
  "interactions",
  "observations",
]);

export function isCacheableKey(key: QueryKey): boolean {
  return Array.isArray(key) && typeof key[0] === "string" && CACHEABLE_ROOTS.has(key[0]);
}

export function serialiseKey(key: QueryKey): string {
  return JSON.stringify(key);
}

export function deserialiseKey(key: string): QueryKey | null {
  try {
    const parsed: unknown = JSON.parse(key);
    return Array.isArray(parsed) ? (parsed as QueryKey) : null;
  } catch {
    return null;
  }
}

export async function writeCache(key: QueryKey, data: unknown): Promise<void> {
  const cryptoKey = await getSessionKey();
  // No session key means no signed-in session on this device: store nothing.
  if (!cryptoKey) return;
  try {
    const record: CacheRecord = {
      key: serialiseKey(key),
      sealed: await sealJSON(cryptoKey, data),
      fetchedAt: Date.now(),
    };
    await idbPut("cache", record);
  } catch {
    /* storage full or blocked: keep working without an offline copy */
  }
}

export async function clearCache(): Promise<void> {
  try {
    await idbClear("cache");
  } catch {
    /* best effort */
  }
}

export async function hydrateCache(
  qc: QueryClient,
  now: number = Date.now(),
): Promise<Record<string, number>> {
  let records: CacheRecord[];
  try {
    records = await idbGetAll<CacheRecord>("cache");
  } catch {
    return {};
  }
  const cryptoKey = await getSessionKey();
  const cutoff = now - CACHE_TTL_MS;
  const fetchedAt: Record<string, number> = {};

  for (const record of records) {
    const expired = !record || typeof record.fetchedAt !== "number" || record.fetchedAt < cutoff;
    if (expired || !cryptoKey || !record.sealed) {
      void idbDelete("cache", record?.key).catch(() => {});
      continue;
    }
    const key = deserialiseKey(record.key);
    if (!key || !isCacheableKey(key)) continue;
    let data: unknown;
    try {
      data = await openJSON(cryptoKey, record.sealed);
    } catch {
      void idbDelete("cache", record.key).catch(() => {});
      continue;
    }
    if (qc.getQueryData(key) === undefined) {
      qc.setQueryData(key, data, { updatedAt: record.fetchedAt });
    }
    fetchedAt[record.key] = record.fetchedAt;
  }
  return fetchedAt;
}
