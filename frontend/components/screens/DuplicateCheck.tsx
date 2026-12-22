"use client";

import { useQuery } from "@tanstack/react-query";
import { TriangleAlert } from "lucide-react";
import Link from "next/link";
import { Checkbox } from "@/components/ui/Checkbox";
import { StatusTag } from "@/components/ui/StatusTag";
import { duplicateCheck, type DuplicateCheckResponse } from "@/lib/api/platform";
import { formatDate } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import type { RegisterValues } from "./RegisterForm";
import { useDebounced } from "./Visits";

/**
 * Runs `POST /patients/duplicate-check` while the form is filled in. Only
 * identifying fields are sent, and only once there is enough to match on
 * (three letters of a name, or a full phone or ABHA number).
 */
export function useDuplicateCheck(v: RegisterValues, facilityId: string | undefined) {
  const phone = v.phone.replace(/\D/g, "");
  const abha = v.abha.replace(/\D/g, "");
  const body = {
    full_name: v.name.trim().length >= 3 ? v.name.trim() : undefined,
    phone: phone.length >= 10 ? phone : undefined,
    abha_id: abha.length === 14 ? abha : undefined,
    age: v.ageMode === "age" && v.age !== null ? v.age : undefined,
    date_of_birth: v.ageMode === "dob" && v.dob ? v.dob : undefined,
    facility_id: facilityId,
  };
  const key = useDebounced(JSON.stringify(body), 500);
  const parsed = JSON.parse(key) as typeof body;
  const enough = Boolean(parsed.full_name || parsed.phone || parsed.abha_id);
  return useQuery<DuplicateCheckResponse>({
    queryKey: ["duplicate-check", key],
    queryFn: () => duplicateCheck(parsed),
    enabled: enough,
    staleTime: 30_000,
    placeholderData: (prev) => prev,
  });
}

export function DuplicatePanel({
  result,
  differentPerson,
  onDifferentPerson,
  showRequired,
}: {
  result: DuplicateCheckResponse;
  differentPerson: boolean;
  onDifferentPerson: (v: boolean) => void;
  showRequired: boolean;
}) {
  const { m, p, tag } = useI18n();
  const blocking = result.candidates.some((c) => c.match !== "possible");
  return (
    <section
      id="dup-panel"
      tabIndex={-1}
      aria-labelledby="dup-h"
      className="flex flex-col gap-3 rounded-card border border-warning/45 bg-warning-surface px-4 py-3 outline-none focus:outline-2 focus:outline-focus"
    >
      <h2 id="dup-h" className="flex items-center gap-2 text-h3 text-ink">
        <TriangleAlert aria-hidden className="size-4 text-warning" />
        {result.candidates.length > 0 ? p(result.candidates.length, m.duplicate.title) : m.duplicate.elsewhereTitle}
      </h2>
      <p className="text-dense text-ink-2">{result.candidates.length > 0 ? m.duplicate.body : m.duplicate.elsewhereBody}</p>
      {result.candidates.length > 0 ? (
        <ul className="divide-y divide-line rounded-control border border-line bg-surface">
          {result.candidates.map((c) => (
            <li key={c.patient_id} className="flex flex-wrap items-center gap-x-4 gap-y-1 px-3 py-2">
              <div className="min-w-0 flex-1">
                <p className="text-dense font-medium">{c.full_name}</p>
                <p className="font-mono text-micro text-ink-3">
                  {[
                    c.uhid,
                    c.date_of_birth ? formatDate(c.date_of_birth, tag) : c.age !== null ? `${c.age} y` : null,
                    c.phone_last4 ? `••••${c.phone_last4}` : null,
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </p>
                {c.reasons.length > 0 ? <p className="text-micro text-ink-2">{c.reasons.join(" · ")}</p> : null}
              </div>
              <StatusTag size="sm" tone={c.match === "possible" ? "neutral" : "warning"} icon="none">
                {m.duplicate.match[c.match]}
              </StatusTag>
              <Link href={`/reception/patients/${c.patient_id}`} className="text-label text-primary underline underline-offset-2">
                {m.duplicate.useRecord}
              </Link>
            </li>
          ))}
        </ul>
      ) : null}
      {blocking ? (
        <div className="flex flex-col gap-1">
          <Checkbox checked={differentPerson} onCheckedChange={onDifferentPerson}>
            {m.duplicate.different}
          </Checkbox>
          {showRequired ? <p className="text-label font-medium text-critical">{m.duplicate.differentRequired}</p> : null}
        </div>
      ) : null}
    </section>
  );
}
