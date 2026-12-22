"use client";

import { OctagonAlert, ShieldQuestion } from "lucide-react";
import type { Patient } from "@/lib/api/types";
import { ageFromDob } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";
import type { AllergyState } from "./allergies";

export function sexLabel(sex: string | null | undefined, m: ReturnType<typeof useI18n>["m"]): string | null {
  const s = (sex ?? "").trim().toUpperCase();
  if (s === "M" || s === "MALE") return m.sex.short.M;
  if (s === "F" || s === "FEMALE") return m.sex.short.F;
  if (s === "O" || s === "OTHER") return m.sex.short.O;
  return null;
}

/**
 * Sticky identity strip: two identifiers (name + UHID/ABHA), age/sex, and the
 * allergy status pinned where it cannot scroll away.
 */
export function IdentityBar({
  patient,
  allergies,
  actions,
}: {
  patient: Patient;
  allergies: AllergyState | null;
  actions?: React.ReactNode;
}) {
  const { m, t } = useI18n();
  const age = patient.age ?? ageFromDob(patient.date_of_birth ?? null);
  const sex = sexLabel(patient.sex ?? patient.gender, m);
  const ageSex = [age !== null && age !== undefined ? t(m.common.yearsShort, { age }) : null, sex].filter(Boolean).join(" · ");
  return (
    <div
      data-identity-bar
      className="sticky top-[calc(var(--spacing-header)+2.5rem)] z-20 border-b border-line bg-surface md:top-header"
    >
      <div className="mx-auto flex max-w-[90rem] flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2.5 sm:px-6">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-3 gap-y-0.5">
          <h1 className="text-h1 break-words text-ink">{patient.full_name}</h1>
          <span className="tabular text-dense text-ink-2">{ageSex || m.common.notAvailable}</span>
          <span className="flex flex-wrap gap-x-3 font-mono text-micro text-ink-3">
            <span>
              {m.patients.uhid} <span className="text-ink-2">{patient.id.slice(0, 8).toUpperCase()}</span>
            </span>
            {patient.abha_id ? (
              <span>
                {m.patients.abha} <span className="text-ink-2">{patient.abha_id}</span>
              </span>
            ) : null}
          </span>
        </div>
        <AllergyChip state={allergies} />
        {actions ? <div className="ml-auto flex items-center gap-2">{actions}</div> : null}
      </div>
    </div>
  );
}

function AllergyChip({ state }: { state: AllergyState | null }) {
  const { m } = useI18n();
  if (!state) {
    return <span className="h-7 w-40 rounded-[4px] bg-sunken" aria-hidden />;
  }
  if (state.kind === "unknown") {
    return (
      <span
        data-status="warning"
        className="inline-flex min-h-7 items-center gap-1.5 rounded-[4px] border border-warning/40 bg-warning-surface px-2 text-label font-medium text-warning"
      >
        <ShieldQuestion aria-hidden className="size-4" />
        {m.snapshot.allergyUnknown}
      </span>
    );
  }
  if (state.kind === "nkda") {
    return (
      <span className="inline-flex min-h-7 items-center gap-1.5 rounded-[4px] border border-line bg-surface px-2 text-label text-ink">
        {m.snapshot.allergyNkda}
      </span>
    );
  }
  return (
    <span
      data-status="critical"
      className="inline-flex min-h-7 max-w-full flex-wrap items-center gap-x-1.5 rounded-[4px] border border-critical/50 bg-critical-surface px-2 py-0.5 text-label text-ink"
    >
      <OctagonAlert aria-hidden className="size-4 text-critical" />
      <span className="font-semibold text-critical">{m.snapshot.allergiesTitle}:</span>
      {state.allergies.map((a, i) => (
        <span key={a.label} className={cn("font-medium", !a.verified && "pencil")}>
          {a.label}
          {!a.verified ? <span className="sr-only"> ({m.snapshot.notVerified})</span> : null}
          {i < state.allergies.length - 1 ? "," : ""}
        </span>
      ))}
    </span>
  );
}
