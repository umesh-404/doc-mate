/**
 * Durable write queue (outbox).
 *
 * Writes made while offline are sealed (lib/offline/crypto.ts) and kept in
 * IndexedDB until they reach the server. A queued write never looks like a
 * saved one in the UI.
 *
 * Idempotency: each item carries a stable client id sent as
 * X-Client-Request-Id. An item found `inflight` at startup may or may not have
 * been applied, so it is parked as a conflict for a human instead of re-sent:
 * a duplicate prescription upload is worse than a prompt.
 */

import { API_BASE, CSRF_COOKIE, CSRF_HEADER, readCookie, toApiError } from "@/lib/api/client";
import type { DocumentType, NewPatient, Patient } from "@/lib/api/types";
import { ensureSessionKey, getSessionKey, openBytes, openJSON, sealBytes, sealJSON } from "./crypto";
import { idbDelete, idbGet, idbGetAll, idbPut, type OutboxRecord, type OutboxState } from "./db";

export const MAX_ATTEMPTS = 5;
export const LOCAL_ID_PREFIX = "local-";

export function isLocalId(id: string): boolean {
  return id.startsWith(LOCAL_ID_PREFIX);
}

function newId(): string {
  return crypto.randomUUID();
}

function backoffMs(attempts: number): number {
  return Math.min(2 ** Math.max(1, attempts) * 1000, 5 * 60 * 1000);
}

/* ---- sealed payload shapes ---- */

interface CreatePatientPayload {
  label: string;
  body: NewPatient;
  localPatientId: string;
}
interface UploadPayload {
  label: string;
  filename: string;
  contentType: string;
  docType: DocumentType;
}
interface VerifyPayload {
  label: string;
  itemIds: string[];
}

/** What the UI sees: clear-text routing data plus the decrypted label. */
export interface OutboxView {
  id: string;
  kind: OutboxRecord["kind"];
  state: OutboxState;
  attempts: number;
  createdAt: number;
  lastError: string | null;
  lastStatus?: number | null;
  meta: OutboxRecord["meta"];
  label: string;
}

async function push(
  partial: Pick<OutboxRecord, "id" | "kind" | "meta" | "sealed" | "sealedBlob">,
): Promise<OutboxRecord> {
  const now = Date.now();
  const full: OutboxRecord = {
    ...partial,
    state: "pending",
    attempts: 0,
    createdAt: now,
    nextAttemptAt: now,
    lastError: null,
  };
  await idbPut("outbox", full);
  notify();
  return full;
}

export async function enqueueCreatePatient(body: NewPatient): Promise<{ localPatientId: string }> {
  const key = await ensureSessionKey();
  const id = newId();
  const localPatientId = `${LOCAL_ID_PREFIX}${id}`;
  const payload: CreatePatientPayload = { label: body.full_name, body, localPatientId };
  await push({
    id,
    kind: "create_patient",
    meta: { patientId: localPatientId },
    sealed: await sealJSON(key, payload),
  });
  return { localPatientId };
}

export async function enqueueUpload(input: {
  patientId: string;
  file: Blob;
  filename: string;
  docType: DocumentType;
}): Promise<void> {
  const key = await ensureSessionKey();
  const payload: UploadPayload = {
    label: input.filename,
    filename: input.filename,
    contentType: input.file.type || "application/octet-stream",
    docType: input.docType,
  };
  await push({
    id: newId(),
    kind: "upload_document",
    meta: { patientId: input.patientId, size: input.file.size },
    sealed: await sealJSON(key, payload),
    sealedBlob: await sealBytes(key, await input.file.arrayBuffer()),
  });
}

export async function enqueueVerify(input: {
  documentId: string;
  itemIds: string[];
  label: string;
}): Promise<void> {
  const key = await ensureSessionKey();
  const payload: VerifyPayload = { label: input.label, itemIds: input.itemIds };
  await push({
    id: newId(),
    kind: "verify_items",
    meta: { documentId: input.documentId, count: input.itemIds.length },
    sealed: await sealJSON(key, payload),
  });
}

/* ---- read ---- */

async function rawList(): Promise<OutboxRecord[]> {
  try {
    const all = await idbGetAll<OutboxRecord>("outbox");
    return all.sort((a, b) => a.createdAt - b.createdAt);
  } catch {
    return [];
  }
}

export async function listOutbox(): Promise<OutboxView[]> {
  const key = await getSessionKey();
  const rows = await rawList();
  const views: OutboxView[] = [];
  for (const r of rows) {
    let label = "";
    if (key) {
      try {
        label = (await openJSON<{ label: string }>(key, r.sealed)).label;
      } catch {
        label = "";
      }
    }
    views.push({
      id: r.id,
      kind: r.kind,
      state: r.state,
      attempts: r.attempts,
      createdAt: r.createdAt,
      lastError: r.lastError,
      lastStatus: r.lastStatus,
      meta: r.meta,
      label,
    });
  }
  return views;
}

export async function discardOutboxItem(id: string): Promise<void> {
  await idbDelete("outbox", id);
  notify();
}

export async function retryOutboxItem(id: string): Promise<void> {
  const item = await idbGet<OutboxRecord>("outbox", id);
  if (!item) return;
  await idbPut<OutboxRecord>("outbox", {
    ...item,
    state: "pending",
    attempts: 0,
    nextAttemptAt: Date.now(),
    lastError: null,
    lastStatus: null,
  });
  notify();
}

export async function reconcileInterrupted(): Promise<number> {
  const stuck = (await rawList()).filter((i) => i.state === "inflight");
  for (const item of stuck) {
    await idbPut<OutboxRecord>("outbox", {
      ...item,
      state: "conflict",
      lastError: "interrupted",
      lastStatus: null,
    });
  }
  if (stuck.length) notify();
  return stuck.length;
}

/* ---- change notification ---- */

type Listener = () => void;
const listeners = new Set<Listener>();
export function subscribeOutbox(fn: Listener): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}
function notify(): void {
  for (const fn of listeners) fn();
}

/* ---- local id mapping (patients created offline) ---- */

const ID_MAP_KEY = "localIdMap";
export async function getIdMap(): Promise<Record<string, string>> {
  try {
    const row = await idbGet<{ k: string; v: Record<string, string> }>("meta", ID_MAP_KEY);
    return row?.v ?? {};
  } catch {
    return {};
  }
}
async function recordIdMapping(localId: string, serverId: string): Promise<void> {
  const map = await getIdMap();
  map[localId] = serverId;
  await idbPut("meta", { k: ID_MAP_KEY, v: map });
}

/* ---- replay ---- */

function isConflictStatus(status: number): boolean {
  return [400, 401, 403, 404, 409, 422].includes(status);
}

class WaitingForDependency extends Error {}

async function send(path: string, init: { body?: BodyInit; json?: unknown }, requestId: string) {
  const headers = new Headers({ "X-Client-Request-Id": requestId, Accept: "application/json" });
  const csrf = readCookie(CSRF_COOKIE);
  if (csrf) headers.set(CSRF_HEADER, csrf);
  let body = init.body;
  if (init.json !== undefined) {
    headers.set("Content-Type", "application/json");
    body = JSON.stringify(init.json);
  }
  return fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers,
    body,
    credentials: "same-origin",
  });
}

async function replayOne(item: OutboxRecord, key: CryptoKey): Promise<Response> {
  switch (item.kind) {
    case "create_patient": {
      const p = await openJSON<CreatePatientPayload>(key, item.sealed);
      return send("/patients", { json: p.body }, item.id);
    }
    case "upload_document": {
      const p = await openJSON<UploadPayload>(key, item.sealed);
      const map = await getIdMap();
      const raw = item.meta.patientId ?? "";
      const patientId = isLocalId(raw) ? (map[raw] ?? raw) : raw;
      if (isLocalId(patientId)) throw new WaitingForDependency();
      if (!item.sealedBlob) throw new Error("missing file");
      const bytes = await openBytes(key, item.sealedBlob);
      const form = new FormData();
      form.set("patient_id", patientId);
      form.set("doc_type", p.docType);
      form.set("file", new Blob([bytes], { type: p.contentType }), p.filename);
      return send("/documents", { body: form }, item.id);
    }
    case "verify_items": {
      const p = await openJSON<VerifyPayload>(key, item.sealed);
      return send(
        `/documents/${encodeURIComponent(item.meta.documentId ?? "")}/verify`,
        { json: { item_ids: p.itemIds } },
        item.id,
      );
    }
  }
}

export interface ReplayResult {
  attempted: number;
  succeeded: number;
  conflicted: number;
  failed: number;
  resolved: Record<string, string>;
  offline: boolean;
}

let replaying = false;

export async function replayOutbox(): Promise<ReplayResult> {
  const result: ReplayResult = {
    attempted: 0,
    succeeded: 0,
    conflicted: 0,
    failed: 0,
    resolved: {},
    offline: false,
  };
  if (replaying) return result;
  if (typeof navigator !== "undefined" && navigator.onLine === false) {
    result.offline = true;
    return result;
  }
  const key = await getSessionKey();
  if (!key) return result;
  replaying = true;
  try {
    const now = Date.now();
    const queue = (await rawList()).filter((i) => i.state === "pending" && i.nextAttemptAt <= now);
    for (const item of queue) {
      const attempts = item.attempts + 1;
      await idbPut<OutboxRecord>("outbox", { ...item, state: "inflight", attempts });
      result.attempted += 1;

      let res: Response;
      try {
        res = await replayOne(item, key);
      } catch (err) {
        const waiting = err instanceof WaitingForDependency;
        const exhausted = !waiting && attempts >= MAX_ATTEMPTS;
        await idbPut<OutboxRecord>("outbox", {
          ...item,
          attempts: waiting ? item.attempts : attempts,
          state: exhausted ? "failed" : "pending",
          nextAttemptAt: Date.now() + backoffMs(attempts),
          lastError: waiting ? "waiting_for_patient" : "network",
          lastStatus: 0,
        });
        if (exhausted) result.failed += 1;
        if (typeof navigator !== "undefined" && navigator.onLine === false) {
          result.offline = true;
          break;
        }
        continue;
      }

      if (res.ok) {
        if (item.kind === "create_patient" && item.meta.patientId) {
          try {
            const patient = (await res.json()) as Patient;
            await recordIdMapping(item.meta.patientId, patient.id);
            result.resolved[item.meta.patientId] = patient.id;
          } catch {
            /* the write landed even if the body is unreadable */
          }
        }
        await idbDelete("outbox", item.id);
        result.succeeded += 1;
        continue;
      }

      const error = await toApiError(res);
      if (isConflictStatus(res.status)) {
        await idbPut<OutboxRecord>("outbox", {
          ...item,
          attempts,
          state: "conflict",
          lastError: error.message,
          lastStatus: res.status,
        });
        result.conflicted += 1;
        continue;
      }
      const exhausted = attempts >= MAX_ATTEMPTS;
      await idbPut<OutboxRecord>("outbox", {
        ...item,
        attempts,
        state: exhausted ? "failed" : "pending",
        nextAttemptAt: Date.now() + backoffMs(attempts),
        lastError: error.message,
        lastStatus: res.status,
      });
      if (exhausted) result.failed += 1;
    }
  } finally {
    replaying = false;
    notify();
  }
  return result;
}
