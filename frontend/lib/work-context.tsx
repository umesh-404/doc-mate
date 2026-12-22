"use client";

/**
 * The facility and department a member of staff is working in right now.
 *
 * Options come from the user's own active staff assignments
 * (`GET /staff-assignments`, which non-admins only see for themselves) and the
 * departments of those facilities. A facility-wide assignment covers every
 * active department there; a department assignment covers just that one.
 * The choice is stored per user in localStorage (ids only, no PHI) and
 * restored at the next sign-in on this device. With a single option it is
 * chosen automatically.
 */

import { useQueries } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useMemo, useSyncExternalStore } from "react";
import { listDepartments, type Department, type Facility } from "@/lib/api/platform";
import { qk, useAssignments, useFacilities } from "@/lib/queries";
import { useSession } from "@/lib/session";

export interface WorkOption {
  key: string;
  facility: Facility;
  department: Department;
}

interface WorkContextValue {
  options: WorkOption[];
  current: WorkOption | null;
  /** True while assignments or departments are still loading. */
  loading: boolean;
  /** The assignments could not be read (network or server). */
  error: unknown;
  /** More than one option and none chosen yet. */
  needsChoice: boolean;
  choose: (key: string) => void;
}

const WorkContext = createContext<WorkContextValue | null>(null);

const storageKey = (userId: string) => `dm_ctx:${userId}`;
const listeners = new Set<() => void>();

function subscribe(fn: () => void) {
  listeners.add(fn);
  const onStorage = (e: StorageEvent) => {
    if (e.key?.startsWith("dm_ctx:")) fn();
  };
  window.addEventListener("storage", onStorage);
  return () => {
    listeners.delete(fn);
    window.removeEventListener("storage", onStorage);
  };
}

function readStored(userId: string): string | null {
  try {
    return window.localStorage.getItem(storageKey(userId));
  } catch {
    return null;
  }
}

export function writeStoredContext(userId: string, key: string) {
  try {
    window.localStorage.setItem(storageKey(userId), key);
  } catch {
    /* storage blocked: the choice lasts for this page only */
  }
  for (const fn of listeners) fn();
}

export function WorkContextProvider({ children }: { children: React.ReactNode }) {
  const { user } = useSession();
  const isAdmin = user.role === "admin";
  const assignments = useAssignments(null);
  const facilities = useFacilities();

  const mine = useMemo(
    () => (assignments.data ?? []).filter((a) => a.is_active && (isAdmin || a.user_id === user.id)),
    [assignments.data, isAdmin, user.id],
  );
  const facilityIds = useMemo(() => {
    if (isAdmin) return (facilities.data ?? []).filter((f) => f.is_active).map((f) => f.id);
    return Array.from(new Set(mine.map((a) => a.facility_id)));
  }, [isAdmin, facilities.data, mine]);

  // `combine` keeps the array referentially stable until a result changes.
  const depts = useQueries({
    queries: facilityIds.map((id) => ({
      queryKey: qk.departments(id, false),
      queryFn: () => listDepartments(id),
      staleTime: 5 * 60_000,
    })),
    combine: (results) => ({ data: results.map((q) => q.data), pending: results.some((q) => q.isPending) }),
  });
  const deptData = depts.data;
  const options = useMemo<WorkOption[]>(() => {
    const facilityById = new Map((facilities.data ?? []).map((f) => [f.id, f]));
    const out: WorkOption[] = [];
    facilityIds.forEach((fid, i) => {
      const facility = facilityById.get(fid);
      const depts = (deptData[i] ?? []).filter((d) => d.is_active);
      if (!facility) return;
      const own = mine.filter((a) => a.facility_id === fid);
      const facilityWide = isAdmin || own.some((a) => a.department_id === null);
      const allowed = new Set(own.map((a) => a.department_id).filter(Boolean));
      for (const d of depts) {
        if (facilityWide || allowed.has(d.id)) out.push({ key: `${fid}:${d.id}`, facility, department: d });
      }
    });
    return out;
  }, [facilities.data, facilityIds, mine, isAdmin, deptData]);

  const stored = useSyncExternalStore(
    subscribe,
    () => readStored(user.id),
    () => null,
  );
  const current = options.find((o) => o.key === stored) ?? (options.length === 1 ? options[0]! : null);
  const loading = assignments.isPending || facilities.isPending || depts.pending;

  const choose = useCallback((key: string) => writeStoredContext(user.id, key), [user.id]);

  const value = useMemo<WorkContextValue>(
    () => ({
      options,
      current,
      loading,
      error: assignments.error ?? facilities.error ?? null,
      needsChoice: !loading && !current && options.length > 1,
      choose,
    }),
    [options, current, loading, assignments.error, facilities.error, choose],
  );

  return <WorkContext.Provider value={value}>{children}</WorkContext.Provider>;
}

export function useWorkContext(): WorkContextValue {
  const ctx = useContext(WorkContext);
  if (!ctx) throw new Error("useWorkContext must be used inside WorkContextProvider");
  return ctx;
}
