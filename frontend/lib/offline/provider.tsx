"use client";

/**
 * Offline runtime for the app: connectivity state, the read-cache bridge into
 * TanStack Query, and the outbox's replay triggers.
 *
 * Mounted inside QueryClientProvider (it needs the client) and outside
 * AuthProvider (sign-out reaches the wipe helper directly, not through here).
 */

import { useQueryClient, type QueryKey } from "@tanstack/react-query";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { hydrateCache, isCacheableKey, serialiseKey, writeCache } from "./cache";
import {
  discardOutboxItem,
  listOutbox,
  reconcileInterrupted,
  replayOutbox,
  retryOutboxItem,
  subscribeOutbox,
  type OutboxView,
} from "./outbox";

/** While anything is queued, retry on a slow timer as well as on `online`. */
const RETRY_TICK_MS = 20_000;

type OfflineContextValue = {
  /** Live connectivity, from the browser. Optimistic by nature: `true` only
   *  means the device has a network, not that the API is reachable. */
  online: boolean;
  /** True once the IndexedDB read-cache has been merged into the QueryClient. */
  hydrated: boolean;
  /** When this query key last came back from the server, or null if never. */
  lastSyncedAt: (key: QueryKey) => number | null;
  outbox: OutboxView[];
  pendingCount: number;
  attentionCount: number;
  syncing: boolean;
  syncNow: () => Promise<void>;
  retryItem: (id: string) => Promise<void>;
  discardItem: (id: string) => Promise<void>;
};

const OfflineContext = createContext<OfflineContextValue | null>(null);

function subscribeOnline(fn: () => void): () => void {
  window.addEventListener("online", fn);
  window.addEventListener("offline", fn);
  return () => {
    window.removeEventListener("online", fn);
    window.removeEventListener("offline", fn);
  };
}

function readOnline(): boolean {
  if (typeof navigator === "undefined") return true;
  return navigator.onLine !== false;
}

export function OfflineProvider({ children }: { children: React.ReactNode }) {
  const qc = useQueryClient();
  // Server snapshot assumes online; the client snapshot follows the browser.
  const online = useSyncExternalStore(subscribeOnline, readOnline, () => true);
  const [hydrated, setHydrated] = useState(false);
  const [fetchedAt, setFetchedAt] = useState<Record<string, number>>({});
  const [outbox, setOutbox] = useState<OutboxView[]>([]);
  const [syncing, setSyncing] = useState(false);
  const syncingRef = useRef(false);

  const refreshOutbox = useCallback(() => {
    void listOutbox().then(setOutbox);
  }, []);

  const runReplay = useCallback(async () => {
    if (syncingRef.current) return;
    syncingRef.current = true;
    setSyncing(true);
    try {
      const result = await replayOutbox();
      if (result.succeeded > 0 || Object.keys(result.resolved).length > 0) {
        // Anything the server now owns must be re-read rather than trusted from
        // local state — the backend assigns ids, statuses and timestamps.
        await qc.invalidateQueries();
      }
    } finally {
      syncingRef.current = false;
      setSyncing(false);
      refreshOutbox();
    }
  }, [qc, refreshOutbox]);

  /* ---- startup: purge, hydrate, reconcile ---- */
  useEffect(() => {
    let active = true;

    void (async () => {
      // hydrateCache drops anything past the TTL before seeding the client.
      const seeded = await hydrateCache(qc);
      if (!active) return;
      setFetchedAt((prev) => ({ ...seeded, ...prev }));
      setHydrated(true);
      await reconcileInterrupted();
      if (!active) return;
      refreshOutbox();
      if (readOnline()) void runReplay();
    })();

    return () => {
      active = false;
    };
  }, [qc, refreshOutbox, runReplay]);

  /* ---- mirror successful queries into IndexedDB ---- */
  useEffect(() => {
    const unsubscribe = qc.getQueryCache().subscribe((event) => {
      if (event.type !== "updated") return;
      const action = event.action as { type: string; data?: unknown };
      if (action.type !== "success") return;
      const key = event.query.queryKey;
      if (!isCacheableKey(key)) return;
      if (action.data === undefined) return;
      const serialised = serialiseKey(key);
      const now = Date.now();
      setFetchedAt((prev) => ({ ...prev, [serialised]: now }));
      void writeCache(key, action.data);
    });
    return unsubscribe;
  }, [qc]);

  /* ---- outbox change notifications ---- */
  useEffect(() => subscribeOutbox(refreshOutbox), [refreshOutbox]);

  /* ---- connectivity transitions ---- */
  useEffect(() => {
    const goOnline = () => {
      void runReplay();
      // Paused queries resume on their own, but a nudge makes the snapshot
      // refresh the moment the link returns rather than on next focus.
      void qc.invalidateQueries();
    };
    window.addEventListener("online", goOnline);
    return () => window.removeEventListener("online", goOnline);
  }, [qc, runReplay]);

  /* ---- slow retry tick while work is queued ---- */
  const hasPending = outbox.some((i) => i.state === "pending" || i.state === "inflight");
  useEffect(() => {
    if (!hasPending || !online) return;
    const timer = window.setInterval(() => void runReplay(), RETRY_TICK_MS);
    return () => window.clearInterval(timer);
  }, [hasPending, online, runReplay]);

  const lastSyncedAt = useCallback(
    (key: QueryKey) => fetchedAt[serialiseKey(key)] ?? null,
    [fetchedAt],
  );

  const retryItem = useCallback(
    async (id: string) => {
      await retryOutboxItem(id);
      await runReplay();
    },
    [runReplay],
  );

  const discardItem = useCallback(async (id: string) => {
    await discardOutboxItem(id);
  }, []);

  const pendingCount = outbox.filter(
    (i) => i.state === "pending" || i.state === "inflight",
  ).length;
  const attentionCount = outbox.filter(
    (i) => i.state === "failed" || i.state === "conflict",
  ).length;

  const value = useMemo<OfflineContextValue>(
    () => ({
      online,
      hydrated,
      lastSyncedAt,
      outbox,
      pendingCount,
      attentionCount,
      syncing,
      syncNow: runReplay,
      retryItem,
      discardItem,
    }),
    [
      online,
      hydrated,
      lastSyncedAt,
      outbox,
      pendingCount,
      attentionCount,
      syncing,
      runReplay,
      retryItem,
      discardItem,
    ],
  );

  return <OfflineContext.Provider value={value}>{children}</OfflineContext.Provider>;
}

export function useOffline(): OfflineContextValue {
  const ctx = useContext(OfflineContext);
  if (!ctx) {
    throw new Error("useOffline must be used within an OfflineProvider");
  }
  return ctx;
}

/**
 * Queued writes for one patient, so a screen can show what has not reached the
 * server yet. Returned straight from the outbox — never merged into query data,
 * because query data means "what the server has".
 */
export function usePendingFor(patientId: string | null) {
  const { outbox } = useOffline();
  return useMemo(() => {
    const documents = outbox.filter(
      (i) => i.kind === "upload_document" && (!patientId || i.meta.patientId === patientId),
    );
    const patients = outbox.filter((i) => i.kind === "create_patient");
    const verifications = outbox.filter((i) => i.kind === "verify_items");
    return { documents, patients, verifications };
  }, [outbox, patientId]);
}
