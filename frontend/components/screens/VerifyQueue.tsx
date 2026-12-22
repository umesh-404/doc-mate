"use client";

import { useQueries, useQuery } from "@tanstack/react-query";
import { ListChecks, RotateCw } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";
import { Button, ButtonLink } from "@/components/ui/Button";
import { SkeletonText } from "@/components/ui/Skeleton";
import { EmptyState, QueryErrorState } from "@/components/ui/States";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/Table";
import { Tabs, TabPanel } from "@/components/ui/Tabs";
import { useToast } from "@/components/ui/Toast";
import { getPatient } from "@/lib/api/patients";
import { listJobDocuments, reprocessDocument, type ProcessingStatus } from "@/lib/api/platform";
import { formatRelative } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { qk, useDepartmentQueue } from "@/lib/queries";
import { useWorkContext } from "@/lib/work-context";
import { Page, PageHeader } from "./PageHeader";
import { TokenLabel } from "./Visits";

type Tab = "extracted" | "failed";

/**
 * Documents waiting for a human to confirm their values, ordered by the
 * patient's place in today's queue (who sees the doctor next comes first),
 * then by age. A second tab lists documents that could not be read.
 */
export function VerifyQueue() {
  const { m, p } = useI18n();
  const [tab, setTab] = useState<Tab>("extracted");
  const extracted = useQuery({ queryKey: ["jobs", "extracted"], queryFn: () => listJobDocuments({ status: "extracted", limit: 100 }), refetchInterval: 20_000 });
  const failed = useQuery({ queryKey: ["jobs", "failed"], queryFn: () => listJobDocuments({ status: "failed", limit: 100 }), refetchInterval: 60_000 });
  return (
    <Page wide>
      <PageHeader title={m.verifyQueue.title} description={m.verifyQueue.intro} />
      <Tabs<Tab>
        aria-label={m.verifyQueue.title}
        value={tab}
        onValueChange={setTab}
        tabs={[
          { value: "extracted", label: `${m.verifyQueue.waiting} (${extracted.data?.total ?? "…"})` },
          { value: "failed", label: `${m.verifyQueue.failed} (${failed.data?.total ?? "…"})` },
        ]}
      >
        <TabPanel value="extracted" className="pt-4">
          <DocTable query={extracted} mode="extracted" empty={m.verifyQueue.empty} />
        </TabPanel>
        <TabPanel value="failed" className="pt-4">
          <DocTable query={failed} mode="failed" empty={m.verifyQueue.emptyFailed} />
        </TabPanel>
      </Tabs>
      <span className="sr-only" aria-live="polite">
        {extracted.data ? p(extracted.data.total, m.verifyQueue.count) : ""}
      </span>
    </Page>
  );
}

function DocTable({
  query,
  mode,
  empty,
}: {
  query: ReturnType<typeof useQuery<{ total: number; items: ProcessingStatus[] }>>;
  mode: Tab;
  empty: string;
}) {
  const { m, tag } = useI18n();
  const { notify } = useToast();
  const { current } = useWorkContext();
  const queue = useDepartmentQueue(current?.department.id ?? null, "today");
  const items = useMemo(() => query.data?.items ?? [], [query.data]);
  const patientIds = useMemo(() => Array.from(new Set(items.map((i) => i.patient_id))).slice(0, 60), [items]);
  const patients = useQueries({
    queries: patientIds.map((id) => ({ queryKey: qk.patient(id), queryFn: () => getPatient(id), staleTime: 5 * 60_000 })),
  });
  const names = new Map(patients.map((q, i) => [patientIds[i]!, q.data]));
  const tokenFor = new Map((queue.data?.items ?? []).filter((v) => v.status !== "done" && v.status !== "cancelled").map((v) => [v.patient_id, v]));
  const [busy, setBusy] = useState<string | null>(null);

  const rows = [...items].sort((a, b) => {
    const ta = tokenFor.get(a.patient_id)?.token_number ?? Number.POSITIVE_INFINITY;
    const tb = tokenFor.get(b.patient_id)?.token_number ?? Number.POSITIVE_INFINITY;
    if (ta !== tb) return ta - tb;
    return (a.updated_at ?? "").localeCompare(b.updated_at ?? "");
  });

  if (query.isPending) return <SkeletonText lines={5} />;
  if (query.error) return <QueryErrorState error={query.error} onRetry={() => void query.refetch()} />;
  if (rows.length === 0) return <EmptyState title={empty} />;
  return (
    <div className="overflow-x-auto rounded-card border border-line bg-surface">
      <Table caption={mode === "extracted" ? m.verifyQueue.waiting : m.verifyQueue.failed}>
        <THead>
          <TR>
            <TH>{m.queue.token}</TH>
            <TH>{m.queue.patient}</TH>
            <TH className="max-sm:hidden">{mode === "extracted" ? m.verifyQueue.readAt : m.verifyQueue.reason}</TH>
            <TH className="text-right">
              <span className="sr-only">{m.queue.actions}</span>
            </TH>
          </TR>
        </THead>
        <TBody>
          {rows.map((d) => {
            const person = names.get(d.patient_id);
            const visit = tokenFor.get(d.patient_id);
            return (
              <TR key={d.document_id}>
                <TD className="whitespace-nowrap">{visit ? <TokenLabel label={visit.token_label} /> : <span className="text-ink-3">{m.verifyQueue.noToken}</span>}</TD>
                <TD>
                  <Link href={`/reception/patients/${d.patient_id}`} className="font-medium underline-offset-2 hover:underline">
                    {person?.full_name ?? m.common.loading}
                  </Link>
                  {person?.uhid ? <span className="block font-mono text-micro text-ink-3">{person.uhid}</span> : null}
                </TD>
                <TD className="text-ink-2 max-sm:hidden">
                  {mode === "extracted"
                    ? d.processed_at
                      ? formatRelative(d.processed_at, tag)
                      : ""
                    : `${d.error ?? m.processing.unknownError} · ${d.attempts}×`}
                </TD>
                <TD className="text-right">
                  {mode === "extracted" ? (
                    <ButtonLink href={`/reception/verify/${d.document_id}`} size="sm" variant="primary">
                      <ListChecks aria-hidden />
                      {m.documents.verifyNow}
                    </ButtonLink>
                  ) : (
                    <Button
                      size="sm"
                      busy={busy === d.document_id}
                      onClick={async () => {
                        setBusy(d.document_id);
                        try {
                          await reprocessDocument(d.document_id);
                          notify(m.processing.requeued);
                          void query.refetch();
                        } catch {
                          notify(m.processing.requeueFailed);
                        } finally {
                          setBusy(null);
                        }
                      }}
                    >
                      <RotateCw aria-hidden />
                      {m.processing.reprocess}
                    </Button>
                  )}
                </TD>
              </TR>
            );
          })}
        </TBody>
      </Table>
    </div>
  );
}
