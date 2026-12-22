"use client";

import { Plus } from "lucide-react";
import Link from "next/link";
import { useMemo, useRef, useState } from "react";
import { ButtonLink } from "@/components/ui/Button";
import { SkeletonText } from "@/components/ui/Skeleton";
import { EmptyState, QueryErrorState } from "@/components/ui/States";
import { StatusTag } from "@/components/ui/StatusTag";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/Table";
import type { VisitStatus } from "@/lib/api/platform";
import { formatDate, formatTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { useQueue } from "@/lib/queries";
import { moveFocus, useShortcuts } from "@/lib/shortcuts";
import { cn } from "@/lib/utils";
import { Page, PageHeader } from "./PageHeader";

const STATUSES: VisitStatus[] = ["waiting", "registering", "docs_pending", "ready", "with_doctor", "done"];

function todayIso(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/**
 * Today's OPD queue (reception) or the doctor's worklist. Backed by the
 * platform endpoints (PENDING BACKEND: GET /queue); until they exist the
 * screen says so instead of showing invented patients.
 */
export function QueueView({ mode }: { mode: "reception" | "doctor" }) {
  const { m, p, tag } = useI18n();
  const [date] = useState(todayIso);
  const queue = useQueue(date, mode === "doctor");
  const [filter, setFilter] = useState<VisitStatus | "all">("all");
  const ref = useRef<HTMLDivElement>(null);
  useShortcuts({ j: () => moveFocus(ref.current, 1), k: () => moveFocus(ref.current, -1) });

  const entries = useMemo(() => queue.data?.entries ?? [], [queue.data]);
  const counts = useMemo(() => {
    const c = Object.fromEntries(STATUSES.map((s) => [s, 0])) as Record<VisitStatus, number>;
    for (const e of entries) c[e.status] += 1;
    return c;
  }, [entries]);
  const shown = filter === "all" ? entries : entries.filter((e) => e.status === filter);
  const patientHref = (id: string) => (mode === "doctor" ? `/doctor/patients/${id}` : `/reception/patients/${id}`);

  return (
    <Page wide>
      <PageHeader
        meta={formatDate(new Date(), tag)}
        title={mode === "doctor" ? m.queue.worklist : m.queue.title}
        actions={
          mode === "reception" ? (
            <ButtonLink href="/reception/patients/new" variant="primary">
              <Plus aria-hidden />
              {m.header.navNewPatient}
            </ButtonLink>
          ) : null
        }
      />
      {queue.error ? (
        <QueryErrorState error={queue.error} onRetry={() => void queue.refetch()} feature="GET /queue" />
      ) : null}
      {queue.isPending ? <SkeletonText lines={6} /> : null}
      {queue.data ? (
        <>
          <div role="group" aria-label={m.queue.status} className="flex flex-wrap gap-px overflow-hidden rounded-card border border-line bg-line">
            {(["all", ...STATUSES] as const).map((s) => (
              <button
                key={s}
                type="button"
                aria-pressed={filter === s}
                onClick={() => setFilter(s)}
                className={cn(
                  "flex min-w-[7.5rem] flex-1 flex-col items-start gap-0.5 bg-surface px-3 py-2 text-left hover:bg-sunken",
                  filter === s && "bg-primary-wash [box-shadow:inset_0_-2px_0_var(--primary)]",
                )}
              >
                <span className="text-label text-ink-2">{s === "all" ? m.queue.all : m.queue.counters[s]}</span>
                <span className="tabular font-mono text-h2 text-ink">{s === "all" ? entries.length : counts[s]}</span>
              </button>
            ))}
          </div>
          {entries.length === 0 ? <EmptyState title={m.queue.title} body={m.queue.empty} /> : null}
          {shown.length > 0 ? (
            <div ref={ref} className="overflow-x-auto rounded-card border border-line bg-surface">
              <Table caption={m.queue.title}>
                <THead>
                  <TR>
                    <TH numeric>{m.queue.token}</TH>
                    <TH>{m.queue.patient}</TH>
                    <TH className="max-sm:hidden">{m.queue.arrived}</TH>
                    <TH>{m.queue.status}</TH>
                    <TH className="max-md:hidden">{m.queue.docs}</TH>
                    <TH className="max-lg:hidden">{m.queue.flags}</TH>
                  </TR>
                </THead>
                <TBody>
                  {shown.map((e) => (
                    <TR key={e.visit_id}>
                      <TD numeric>{e.token}</TD>
                      <TD>
                        <Link href={patientHref(e.patient_id)} data-nav-item className="font-medium underline-offset-2 hover:underline">
                          {e.patient_name}
                        </Link>
                        {e.reason ? <span className="block text-micro text-ink-3">{e.reason}</span> : null}
                      </TD>
                      <TD className="tabular text-ink-2 max-sm:hidden">{formatTime(e.arrived_at, tag)}</TD>
                      <TD>
                        <StatusTag size="sm" tone={e.status === "ready" ? "info" : "neutral"} icon="none">
                          {m.queue.counters[e.status]}
                        </StatusTag>
                      </TD>
                      <TD className="max-md:hidden">
                        <span className="tabular font-mono">{e.documents_total ?? 0}</span>
                        {e.documents_unverified ? (
                          <span className="ml-2 text-micro text-pencil">{p(e.documents_unverified, `${m.queue.unverified}|${m.queue.unverified}`)}</span>
                        ) : null}
                      </TD>
                      <TD className="max-lg:hidden">
                        <span className="flex flex-wrap gap-1">
                          {e.has_allergy ? <StatusTag size="sm" tone="critical">{m.queue.allergyFlag}</StatusTag> : null}
                          {e.has_critical ? <StatusTag size="sm" tone="warning">{m.queue.criticalFlag}</StatusTag> : null}
                        </span>
                      </TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            </div>
          ) : null}
        </>
      ) : null}
    </Page>
  );
}
