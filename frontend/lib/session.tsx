"use client";

/**
 * Session state for the signed-in member of staff.
 *
 * The session itself lives in httpOnly cookies set by the API. This provider
 * only mirrors who is signed in, runs the idle lock, and reacts to the
 * API client's global "session expired" signal. Locking never navigates away:
 * the page stays mounted (inert and covered) so a re-login returns the user
 * to exactly where they were, including unsaved form input.
 */

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import * as authApi from "@/lib/api/auth";
import { onSessionExpired } from "@/lib/api/client";
import type { Role, SessionUser } from "@/lib/api/types";
import { createSessionKey, ensureSessionKey } from "@/lib/offline/crypto";
import { homeFor } from "@/lib/session-home";
import { countPendingWrites, wipeOfflineData } from "@/lib/offline/wipe";

export const IDLE_LOCK_MS = 15 * 60 * 1000;
export const IDLE_WARNING_MS = 60 * 1000;
const LAST_USER_KEY = "dm_last_user";

export type LockReason = "idle" | "expired" | null;

type SessionValue = {
  user: SessionUser;
  role: Role;
  lock: LockReason;
  /** Seconds left before the idle lock, while the warning is showing. */
  idleCountdown: number | null;
  stayActive: () => void;
  /** Re-authenticate from the lock dialog. Same user: unlock in place. */
  unlock: (input: { email: string; password: string; totp_code?: string }) => Promise<void>;
  /** Returns the number of unsynced writes that a sign-out would discard. */
  pendingWrites: () => Promise<number>;
  signOut: () => Promise<void>;
  /** After a password change or MFA enrolment: the server's new view of the user. */
  replaceUser: (next: SessionUser) => void;
};

const SessionContext = createContext<SessionValue | null>(null);

export { homeFor };

function readLastUser(): string | null {
  try {
    return window.localStorage.getItem(LAST_USER_KEY);
  } catch {
    return null;
  }
}

/**
 * Called by the login page after a successful sign-in, before navigating.
 * A different member of staff on a shared terminal must not inherit the
 * previous user's offline data.
 */
export async function beginSession(
  user: SessionUser,
  opts: { resumed?: boolean } = {},
): Promise<void> {
  const last = readLastUser();
  const switched = Boolean(last && last !== user.id);
  if (switched) await wipeOfflineData();
  try {
    window.localStorage.setItem(LAST_USER_KEY, user.id);
  } catch {
    /* storage blocked */
  }
  // A resumed session (cookie refresh) keeps its key so the offline cache
  // stays readable; a fresh sign-in always starts a new key.
  if (opts.resumed && !switched) await ensureSessionKey();
  else await createSessionKey();
}

export function SessionProvider({
  initialUser,
  children,
}: {
  initialUser: SessionUser;
  children: React.ReactNode;
}) {
  const router = useRouter();
  const qc = useQueryClient();
  const [user, setUser] = useState<SessionUser>(initialUser);
  const [lock, setLock] = useState<LockReason>(null);
  const [idleCountdown, setIdleCountdown] = useState<number | null>(null);
  const lastActivity = useRef<number>(0);

  /* ---- global 401 after a failed refresh ---- */
  useEffect(() => onSessionExpired(() => setLock((l) => l ?? "expired")), []);

  /* ---- idle lock ---- */
  useEffect(() => {
    lastActivity.current = Date.now();
    const bump = () => {
      lastActivity.current = Date.now();
    };
    const events = ["pointerdown", "keydown", "wheel", "touchstart"] as const;
    for (const e of events) window.addEventListener(e, bump, { passive: true });
    const timer = window.setInterval(() => {
      if (lock) return;
      const idle = Date.now() - lastActivity.current;
      if (idle >= IDLE_LOCK_MS) {
        setIdleCountdown(null);
        setLock("idle");
        // Revoke server-side too, so a walked-away terminal holds no session.
        void authApi.logout().catch(() => {});
      } else if (idle >= IDLE_LOCK_MS - IDLE_WARNING_MS) {
        setIdleCountdown(Math.ceil((IDLE_LOCK_MS - idle) / 1000));
      } else {
        setIdleCountdown((c) => (c === null ? c : null));
      }
    }, 1000);
    return () => {
      for (const e of events) window.removeEventListener(e, bump);
      window.clearInterval(timer);
    };
  }, [lock]);

  const stayActive = useCallback(() => {
    lastActivity.current = Date.now();
    setIdleCountdown(null);
  }, []);

  const signOut = useCallback(async () => {
    try {
      await authApi.logout();
    } catch {
      /* the local wipe still runs */
    }
    qc.clear();
    await wipeOfflineData();
    router.replace("/login");
    router.refresh();
  }, [qc, router]);

  const unlock = useCallback<SessionValue["unlock"]>(
    async (input) => {
      const next = await authApi.login(input);
      if (next.id !== user.id) {
        // Someone else took over the terminal: nothing of the previous
        // session may remain visible or cached.
        qc.clear();
        await beginSession(next);
        setLock(null);
        router.replace(homeFor(next.role));
        router.refresh();
        return;
      }
      await createSessionKey();
      setUser(next);
      setLock(null);
      lastActivity.current = Date.now();
      await qc.invalidateQueries();
    },
    [qc, router, user.id],
  );

  const value = useMemo<SessionValue>(
    () => ({
      user,
      role: user.role,
      lock,
      idleCountdown,
      stayActive,
      unlock,
      pendingWrites: countPendingWrites,
      signOut,
      replaceUser: (next: SessionUser) => setUser(next),
    }),
    [user, lock, idleCountdown, stayActive, unlock, signOut],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession(): SessionValue {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error("useSession must be used inside SessionProvider");
  return ctx;
}
