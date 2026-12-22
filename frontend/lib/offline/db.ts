/**
 * Minimal IndexedDB layer for the offline store.
 *
 * PRIVACY: everything here is PHI on a possibly shared terminal.
 *   1. Records are sealed with the per-session key (lib/offline/crypto.ts).
 *   2. Records expire after CACHE_TTL_MS (one OPD shift).
 *   3. Sign-out deletes the key and then the whole database (wipe.ts).
 */

import type { Sealed } from "./crypto";

export const DB_NAME = "docmate-offline";
/** v2: encrypted records and a `keys` store (v1 plaintext data is dropped). */
export const DB_VERSION = 2;

/** Twelve hours: covers one OPD shift and a short outage, not a week. */
export const CACHE_TTL_MS = 12 * 60 * 60 * 1000;

export type StoreName = "cache" | "outbox" | "meta" | "keys";

export interface CacheRecord {
  /** JSON of the query key: ids and literals only, never patient content. */
  key: string;
  sealed: Sealed;
  fetchedAt: number;
}

export type OutboxState = "pending" | "inflight" | "conflict" | "failed";
export type OutboxKind = "create_patient" | "upload_document" | "verify_items";

export interface OutboxRecord {
  id: string;
  kind: OutboxKind;
  state: OutboxState;
  attempts: number;
  createdAt: number;
  nextAttemptAt: number;
  lastError: string | null;
  lastStatus?: number | null;
  /** Non-PHI routing data, kept in clear so the queue can be listed. */
  meta: { patientId?: string; documentId?: string; size?: number; count?: number };
  /** PHI payload (names, form body, labels), sealed. */
  sealed: Sealed;
  /** File bytes for uploads, sealed separately. */
  sealedBlob?: Sealed;
}

let dbPromise: Promise<IDBDatabase> | null = null;

export function idbAvailable(): boolean {
  return typeof indexedDB !== "undefined";
}

export function openDB(): Promise<IDBDatabase> {
  if (!idbAvailable()) return Promise.reject(new Error("IndexedDB unavailable"));
  if (!dbPromise) {
    dbPromise = new Promise<IDBDatabase>((resolve, reject) => {
      const req = indexedDB.open(DB_NAME, DB_VERSION);
      req.onupgradeneeded = (event) => {
        const db = req.result;
        // v1 stored plaintext PHI. Never carry it forward.
        if (event.oldVersion < 2) {
          for (const name of Array.from(db.objectStoreNames)) db.deleteObjectStore(name);
        }
        db.createObjectStore("cache", { keyPath: "key" });
        db.createObjectStore("outbox", { keyPath: "id" }).createIndex("state", "state");
        db.createObjectStore("meta", { keyPath: "k" });
        db.createObjectStore("keys", { keyPath: "k" });
      };
      req.onsuccess = () => {
        const db = req.result;
        db.onversionchange = () => {
          db.close();
          dbPromise = null;
        };
        resolve(db);
      };
      req.onerror = () => reject(req.error ?? new Error("IndexedDB open failed"));
      req.onblocked = () => reject(new Error("IndexedDB open blocked"));
    }).catch((err) => {
      dbPromise = null;
      throw err;
    });
  }
  return dbPromise;
}

export function resetDBHandle(): void {
  dbPromise = null;
}

function run<T>(
  store: StoreName,
  mode: IDBTransactionMode,
  fn: (s: IDBObjectStore) => IDBRequest<T>,
): Promise<T> {
  return openDB().then(
    (db) =>
      new Promise<T>((resolve, reject) => {
        const tx = db.transaction(store, mode);
        const req = fn(tx.objectStore(store));
        req.onsuccess = () => resolve(req.result);
        req.onerror = () => reject(req.error ?? new Error("IndexedDB request failed"));
      }),
  );
}

export function idbPut<T>(store: StoreName, value: T): Promise<void> {
  return run<IDBValidKey>(store, "readwrite", (s) => s.put(value)).then(() => undefined);
}
export function idbGet<T>(store: StoreName, key: IDBValidKey): Promise<T | undefined> {
  return run<T | undefined>(store, "readonly", (s) => s.get(key) as IDBRequest<T | undefined>);
}
export function idbGetAll<T>(store: StoreName): Promise<T[]> {
  return run<T[]>(store, "readonly", (s) => s.getAll() as IDBRequest<T[]>);
}
export function idbDelete(store: StoreName, key: IDBValidKey): Promise<void> {
  return run<undefined>(store, "readwrite", (s) => s.delete(key)).then(() => undefined);
}
export function idbClear(store: StoreName): Promise<void> {
  return run<undefined>(store, "readwrite", (s) => s.clear()).then(() => undefined);
}

export function deleteDatabase(): Promise<void> {
  resetDBHandle();
  if (!idbAvailable()) return Promise.resolve();
  return new Promise<void>((resolve) => {
    const req = indexedDB.deleteDatabase(DB_NAME);
    req.onsuccess = () => resolve();
    req.onerror = () => resolve();
    req.onblocked = () => resolve();
  });
}
