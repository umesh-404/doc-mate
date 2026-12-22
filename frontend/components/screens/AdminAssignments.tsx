"use client";

import { useQueries, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Select";
import { Sheet } from "@/components/ui/Sheet";
import { SkeletonText } from "@/components/ui/Skeleton";
import { QueryErrorState } from "@/components/ui/States";
import { useToast } from "@/components/ui/Toast";
import type { AdminUser } from "@/lib/api/admin";
import { ApiError } from "@/lib/api/client";
import { contextsFor, createAssignment, deactivateAssignment, listDepartments, type RoleContext } from "@/lib/api/platform";
import { useI18n } from "@/lib/i18n/client";
import { qk, useAssignments, useDepartments, useFacilities } from "@/lib/queries";

const WHOLE = "__facility__";

/**
 * Where a member of staff may work. Removing an assignment takes effect at
 * once (the API checks scope on every request).
 */
export function AssignmentsSheet({ user, onOpenChange }: { user: AdminUser | null; onOpenChange: (o: boolean) => void }) {
  const { m } = useI18n();
  return (
    <Sheet
      open={user !== null}
      onOpenChange={onOpenChange}
      title={m.assignments.title}
      description={user ? `${user.full_name ?? user.email} · ${m.roles[user.role]}` : undefined}
    >
      {user ? <AssignmentsBody key={user.id} user={user} /> : null}
    </Sheet>
  );
}

function AssignmentsBody({ user }: { user: AdminUser }) {
  const { m } = useI18n();
  const qc = useQueryClient();
  const { notify } = useToast();
  const assignments = useAssignments(user.id);
  const facilities = useFacilities();
  const [facilityId, setFacilityId] = useState<string | null>(null);
  const departments = useDepartments(facilityId);
  const [departmentId, setDepartmentId] = useState<string>(WHOLE);
  const contexts = contextsFor(user.role);
  const [ctx, setCtx] = useState<RoleContext>(contexts[0]!);
  const [busy, setBusy] = useState<string | null>(null);
  const facilityName = useMemo(() => new Map((facilities.data ?? []).map((f) => [f.id, f.name])), [facilities.data]);
  const assignedFacilities = Array.from(new Set((assignments.data ?? []).map((a) => a.facility_id)));
  const deptQueries = useQueries({
    queries: assignedFacilities.map((id) => ({
      queryKey: qk.departments(id, true),
      queryFn: () => listDepartments(id, true),
      staleTime: 5 * 60_000,
    })),
  });
  const deptNames = new Map(deptQueries.flatMap((q) => (q.data ?? []).map((d) => [d.id, d.name] as const)));

  const refresh = () => qc.invalidateQueries({ queryKey: ["assignments"] });
  const err = (e: unknown) =>
    notify(m.assignments.failed, e instanceof ApiError ? `${e.status} ${e.code}` : undefined);

  const active = (assignments.data ?? []).filter((a) => a.is_active);
  return (
    <div className="flex flex-col gap-6 p-5">
      <section aria-labelledby="as-current" className="flex flex-col gap-2">
        <h3 id="as-current" className="text-h3">
          {m.assignments.current}
        </h3>
        {assignments.isPending ? <SkeletonText lines={3} /> : null}
        {assignments.error ? <QueryErrorState error={assignments.error} /> : null}
        {assignments.data && active.length === 0 ? <p className="text-dense text-ink-2">{m.assignments.none}</p> : null}
        {active.length > 0 ? (
          <ul className="divide-y divide-line rounded-card border border-line">
            {active.map((a) => (
              <li key={a.id} className="flex flex-wrap items-center gap-3 px-3 py-2">
                <div className="min-w-0 flex-1">
                  <p className="text-dense font-medium">{facilityName.get(a.facility_id) ?? a.facility_id.slice(0, 8)}</p>
                  <p className="text-micro text-ink-3">
                    {a.department_id ? (deptNames.get(a.department_id) ?? m.assignments.department) : m.assignments.wholeFacility} ·{" "}
                    {m.assignments.contexts[a.role_context]}
                  </p>
                </div>
                <Button
                  size="sm"
                  variant="quiet"
                  busy={busy === a.id}
                  onClick={async () => {
                    setBusy(a.id);
                    try {
                      await deactivateAssignment(a.id);
                      await refresh();
                    } catch (e) {
                      err(e);
                    } finally {
                      setBusy(null);
                    }
                  }}
                >
                  {m.assignments.remove}
                </Button>
              </li>
            ))}
          </ul>
        ) : null}
      </section>
      <section aria-labelledby="as-add" className="flex flex-col gap-3 border-t border-line pt-5">
        <h3 id="as-add" className="text-h3">
          {m.assignments.add}
        </h3>
        <Field label={m.assignments.facility} required>
          <Select<string>
            value={facilityId}
            onValueChange={(v) => {
              setFacilityId(v);
              setDepartmentId(WHOLE);
            }}
            placeholder={m.assignments.chooseFacility}
            options={(facilities.data ?? []).filter((f) => f.is_active).map((f) => ({ value: f.id, label: f.name }))}
          />
        </Field>
        <Field label={m.assignments.department}>
          <Select<string>
            value={departmentId}
            onValueChange={setDepartmentId}
            options={[
              { value: WHOLE, label: m.assignments.wholeFacility },
              ...(departments.data ?? []).filter((d) => d.is_active).map((d) => ({ value: d.id, label: d.name })),
            ]}
          />
        </Field>
        <Field label={m.assignments.context}>
          <Select<RoleContext> value={ctx} onValueChange={setCtx} options={contexts.map((c) => ({ value: c, label: m.assignments.contexts[c] }))} />
        </Field>
        <Button
          variant="primary"
          className="self-start"
          disabled={!facilityId}
          busy={busy === "add"}
          onClick={async () => {
            if (!facilityId) return;
            setBusy("add");
            try {
              await createAssignment({
                user_id: user.id,
                facility_id: facilityId,
                department_id: departmentId === WHOLE ? null : departmentId,
                role_context: ctx,
              });
              await refresh();
              notify(m.assignments.added);
            } catch (e) {
              err(e);
            } finally {
              setBusy(null);
            }
          }}
        >
          {m.assignments.addSubmit}
        </Button>
      </section>
    </div>
  );
}
