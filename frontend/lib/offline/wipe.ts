/**
 * Sign-out wipe. Shared terminals must not keep any PHI after sign-out,
 * timeout or a user switch. Order matters:
 *   1. destroy the session key (crypto-shred whatever might survive),
 *   2. delete Cache Storage (the service worker caches only the app shell,
 *      but an older version may have cached API responses),
 *   3. delete the IndexedDB database.
 */

import { destroySessionKey } from "./crypto";
import { deleteDatabase, idbAvailable, idbGetAll, resetDBHandle } from "./db";

export interface WipeReport {
  cachesDeleted: number;
  databaseDeleted: boolean;
  pendingDiscarded: number;
  errors: string[];
}

export async function countPendingWrites(): Promise<number> {
  if (!idbAvailable()) return 0;
  try {
    return (await idbGetAll<unknown>("outbox")).length;
  } catch {
    return 0;
  }
}

export async function wipeOfflineData(): Promise<WipeReport> {
  const report: WipeReport = {
    cachesDeleted: 0,
    databaseDeleted: false,
    pendingDiscarded: await countPendingWrites(),
    errors: [],
  };

  await destroySessionKey();

  if (typeof caches !== "undefined") {
    try {
      const keys = await caches.keys();
      const results = await Promise.all(keys.map((k) => caches.delete(k)));
      report.cachesDeleted = results.filter(Boolean).length;
    } catch (err) {
      report.errors.push(`caches: ${String(err)}`);
    }
  }

  try {
    await deleteDatabase();
    report.databaseDeleted = await verifyDatabaseGone();
    if (!report.databaseDeleted) report.errors.push("indexeddb: delete blocked by another tab");
  } catch (err) {
    report.errors.push(`indexeddb: ${String(err)}`);
  }
  resetDBHandle();
  return report;
}

async function verifyDatabaseGone(): Promise<boolean> {
  if (!idbAvailable()) return true;
  const f = indexedDB as IDBFactory & { databases?: () => Promise<{ name?: string }[]> };
  if (typeof f.databases === "function") {
    try {
      const list = await f.databases();
      return !list.some((d) => d.name === "docmate-offline");
    } catch {
      /* fall through */
    }
  }
  try {
    const rows = await idbGetAll<unknown>("cache");
    const queued = await idbGetAll<unknown>("outbox");
    return rows.length === 0 && queued.length === 0;
  } catch {
    return true;
  }
}
