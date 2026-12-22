/**
 * Encryption for PHI kept in IndexedDB.
 *
 * Every cached record and every queued write is sealed with AES-GCM-256
 * (WebCrypto, available in all supported browsers) under a per-session key:
 *
 * - The key is generated at sign-in with `extractable: false`, so script can
 *   use it but never read its bytes. It is held in memory and, so that an
 *   offline reload still works, stored as a CryptoKey object in IndexedDB
 *   (structured clone keeps it non-extractable).
 * - Sign-out, user switch and TTL expiry delete the key first. That is
 *   crypto-shredding: even a record that a blocked database delete left
 *   behind can no longer be decrypted.
 * - Each seal uses a fresh random 96-bit IV, as AES-GCM requires.
 *
 * Limitation: a key stored in the same browser profile does not defeat an
 * attacker with full disk access to an unlocked profile. Full-disk encryption
 * on shared terminals remains a deployment control. A server-held wrapping
 * key would close this gap (requested from the backend in the handover).
 */

import { idbDelete, idbGet, idbPut } from "./db";

export interface Sealed {
  iv: Uint8Array;
  ct: ArrayBuffer;
}

const KEY_ROW = "session-key";
interface KeyRow {
  k: string;
  key: CryptoKey;
  createdAt: number;
}

let memoryKey: CryptoKey | null = null;

export function cryptoAvailable(): boolean {
  return typeof crypto !== "undefined" && typeof crypto.subtle !== "undefined";
}

/** Create a fresh non-extractable session key (call at sign-in). */
export async function createSessionKey(): Promise<CryptoKey> {
  const key = await crypto.subtle.generateKey({ name: "AES-GCM", length: 256 }, false, [
    "encrypt",
    "decrypt",
  ]);
  memoryKey = key;
  try {
    await idbPut<KeyRow>("keys", { k: KEY_ROW, key, createdAt: Date.now() });
  } catch {
    /* storage blocked: the key lives in memory only for this tab */
  }
  return key;
}

/** The current session key, or null if this session has none yet. */
export async function getSessionKey(): Promise<CryptoKey | null> {
  if (memoryKey) return memoryKey;
  try {
    const row = await idbGet<KeyRow>("keys", KEY_ROW);
    if (row?.key) {
      memoryKey = row.key;
      return row.key;
    }
  } catch {
    /* no database */
  }
  return null;
}

/** Ensure a key exists (used lazily by the cache when a session is active). */
export async function ensureSessionKey(): Promise<CryptoKey> {
  return (await getSessionKey()) ?? createSessionKey();
}

export async function destroySessionKey(): Promise<void> {
  memoryKey = null;
  try {
    await idbDelete("keys", KEY_ROW);
  } catch {
    /* database already gone */
  }
}

/** Test hook: forget the in-memory key without touching storage. */
export function _resetMemoryKey(): void {
  memoryKey = null;
}

export async function sealBytes(key: CryptoKey, data: ArrayBuffer): Promise<Sealed> {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, key, data);
  return { iv, ct };
}

export async function openBytes(key: CryptoKey, sealed: Sealed): Promise<ArrayBuffer> {
  return crypto.subtle.decrypt(
    { name: "AES-GCM", iv: sealed.iv as Uint8Array<ArrayBuffer> },
    key,
    sealed.ct,
  );
}

export async function sealJSON(key: CryptoKey, value: unknown): Promise<Sealed> {
  const bytes = new TextEncoder().encode(JSON.stringify(value));
  return sealBytes(key, bytes.buffer as ArrayBuffer);
}

export async function openJSON<T>(key: CryptoKey, sealed: Sealed): Promise<T> {
  const bytes = await openBytes(key, sealed);
  return JSON.parse(new TextDecoder().decode(bytes)) as T;
}
