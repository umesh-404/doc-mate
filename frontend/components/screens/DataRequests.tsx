"use client";

import { Download, Printer } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Field, Textarea } from "@/components/ui/Field";
import { Segmented } from "@/components/ui/Segmented";
import { Select } from "@/components/ui/Select";
import { Sheet } from "@/components/ui/Sheet";
import { SkeletonText } from "@/components/ui/Skeleton";
import { EmptyState, QueryErrorState } from "@/components/ui/States";
import { StatusTag, type StatusTone } from "@/components/ui/StatusTag";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/Table";
import { useToast } from "@/components/ui/Toast";
import { ApiError } from "@/lib/api/client";
import {
  exportHtmlUrl,
  exportJsonUrl,
  REQUEST_KINDS,
  type DataRequest,
  type DataRequestDetail,
  type RequestKind,
  type RequestStatus,
} from "@/lib/api/compliance";
import { formatDate, formatDateTime, formatRelative } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { useDataRequest, useDataRequests, useRequestNote, useTransitionRequest } from "@/lib/queries";
import { Page, PageHeader } from "./PageHeader";

type Messages = ReturnType<typeof useI18n>["m"];
type Filter = "open" | "overdue" | "fulfilled" | "rejected" | "all";

const STATUS_TONE: Record<RequestStatus, StatusTone> = {
  received: "info",
  in_review: "warning",
  fulfilled: "normal",
  rejected: "neutral",
};

export function RequestStatusTag({ status, size = "md" }: { status: RequestStatus; size?: "sm" | "md" }) {
  const { m } = useI18n();
  return (
    <StatusTag tone={STATUS_TONE[status]} size={size} icon={status === "rejected" ? "rejected" : undefined}>
      {m.dataRights.statuses[status]}
    </StatusTag>
  );
}

/** "Due in 3 days" or a red "Overdue" tag; closed requests show nothing. */
export function DueCell({ request }: { request: DataRequest }) {
  const { m, t, tag } = useI18n();
  if (request.status === "fulfilled" || request.status === "rejected") {
    return <span className="text-ink-3">{request.closed_at ? formatDate(request.closed_at, tag) : "—"}</span>;
  }
  return (
    <span className="flex flex-col items-start gap-0.5">
      {request.overdue ? (
        <StatusTag tone="critical" size="sm">
          {m.dataRights.overdue}
        </StatusTag>
      ) : null}
      <time dateTime={request.due_at} className="tabular text-ink-2" title={formatDateTime(request.due_at, tag)}>
        {t(m.dataRights.dueIn, { when: formatRelative(request.due_at, tag) })}
      </time>
    </span>
  );
}

function errorText(err: unknown, m: Messages): string {
  if (err instanceof ApiError) {
    const known = (m.dataRights.errors as Record<string, string>)[err.code];
    if (known) return known;
    return `${m.dataRights.errors.generic} (${err.status} ${err.code})`;
  }
  return m.dataRights.errors.generic;
}

/**
 * The grievance officer's work queue (admin). Open requests sort by due
 * date; the row opens a side panel with the history and the next step.
 */
export function DataRequestsScreen() {
  const { m } = useI18n();
  const [filter, setFilter] = useState<Filter>("open");
  const [kind, setKind] = useState<RequestKind | "all">("all");
  const [openId, setOpenId] = useState<string | null>(null);
  const list = useDataRequests({
    status: filter === "open" ? "open" : filter === "overdue" || filter === "all" ? undefined : filter,
    overdue: filter === "overdue",
    kind: kind === "all" ? undefined : kind,
  });
  const rows = list.data?.items ?? [];
  return (
    <Page wide>
      <PageHeader meta={m.admin.title} title={m.dataRights.title} description={m.dataRights.intro} />
      <div className="flex flex-wrap items-end gap-x-6 gap-y-3">
        <div className="flex flex-col gap-1.5">
          <span id="dr-filter" className="text-label font-medium text-ink">
            {m.dataRights.filterLabel}
          </span>
          <div className="max-w-full overflow-x-auto">
            <Segmented<Filter>
              aria-label={m.dataRights.filterLabel}
              value={filter}
              onValueChange={setFilter}
              options={(["open", "overdue", "fulfilled", "rejected", "all"] as Filter[]).map((f) => ({ value: f, label: m.dataRights.filters[f] }))}
            />
          </div>
        </div>
        <Field label={m.dataRights.kindFilter} className="w-56">
          <Select<RequestKind | "all">
            value={kind}
            onValueChange={setKind}
            options={[
              { value: "all", label: m.dataRights.allKinds },
              ...REQUEST_KINDS.map((k) => ({ value: k, label: m.dataRights.kinds[k] })),
            ]}
          />
        </Field>
      </div>
      {list.isPending ? <SkeletonText lines={6} /> : null}
      {list.error ? <QueryErrorState error={list.error} onRetry={() => void list.refetch()} /> : null}
      {list.data && rows.length === 0 ? <EmptyState title={filter === "open" ? m.dataRights.emptyOpen : m.dataRights.empty} /> : null}
      {rows.length > 0 ? <RequestTable rows={rows} onOpen={setOpenId} /> : null}
      <Sheet
        open={openId !== null}
        onOpenChange={(o) => {
          if (!o) setOpenId(null);
        }}
        title={m.dataRights.detailTitle}
      >
        {openId ? <RequestDetail id={openId} /> : null}
      </Sheet>
    </Page>
  );
}

function RequestTable({ rows, onOpen }: { rows: DataRequest[]; onOpen: (id: string) => void }) {
  const { m, tag } = useI18n();
  return (
    <div className="overflow-x-auto rounded-card border border-line bg-surface" data-testid="request-table">
      <Table caption={m.dataRights.title}>
        <THead>
          <TR>
            <TH>{m.dataRights.colPatient}</TH>
            <TH>{m.dataRights.colKind}</TH>
            <TH className="max-sm:hidden">{m.dataRights.colStatus}</TH>
            <TH className="max-md:hidden">{m.dataRights.colReceived}</TH>
            <TH>{m.dataRights.colDue}</TH>
          </TR>
        </THead>
        <TBody>
          {rows.map((r) => (
            <TR key={r.id} className={r.overdue ? "bg-critical-surface/40" : undefined}>
              <TD>
                <button
                  type="button"
                  onClick={() => onOpen(r.id)}
                  className="flex min-h-target flex-col items-start text-left hover:underline focus-visible:outline-2 focus-visible:outline-focus"
                >
                  <span className="font-medium text-ink">{r.patient_name ?? m.common.unknown}</span>
                  <span className="font-mono text-micro whitespace-nowrap text-ink-3">{r.patient_uhid ?? r.patient_ref.slice(0, 8)}</span>
                </button>
              </TD>
              <TD>
                <span className="flex flex-wrap items-center gap-1.5">
                  {m.dataRights.kinds[r.kind]}
                  <span className="sm:hidden">
                    <RequestStatusTag status={r.status} size="sm" />
                  </span>
                  {r.patient_restricted ? (
                    <StatusTag size="sm" tone="neutral">
                      {m.dataRights.restricted}
                    </StatusTag>
                  ) : null}
                </span>
              </TD>
              <TD className="max-sm:hidden">
                <RequestStatusTag status={r.status} size="sm" />
              </TD>
              <TD className="tabular whitespace-nowrap text-ink-2 max-md:hidden">{formatDate(r.received_at, tag)}</TD>
              <TD className="sm:whitespace-nowrap">
                <DueCell request={r} />
              </TD>
            </TR>
          ))}
        </TBody>
      </Table>
    </div>
  );
}

function Facts({ items }: { items: [string, React.ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[minmax(7rem,auto)_1fr] gap-x-4 gap-y-2 text-dense max-sm:grid-cols-1 max-sm:gap-y-0.5">
      {items.map(([k, v]) => (
        <div key={k} className="contents">
          <dt className="text-ink-3 max-sm:mt-2">{k}</dt>
          <dd className="min-w-0 break-words text-ink">{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function RequestDetail({ id }: { id: string }) {
  const { m, t, tag } = useI18n();
  const detail = useDataRequest(id);
  if (detail.isPending) return <div className="p-5"><SkeletonText lines={6} /></div>;
  if (detail.error) return <div className="p-5"><QueryErrorState error={detail.error} onRetry={() => void detail.refetch()} /></div>;
  const r = detail.data;
  const corrections = r.payload?.corrections ?? [];
  const nominee = r.payload?.nominee;
  const requester =
    r.requester_relationship === "self"
      ? m.dataRights.relationships.self
      : `${r.requester_name ?? ""} (${m.dataRights.relationships[r.requester_relationship]})`;
  return (
    <div className="flex flex-col gap-6 px-5 py-4" data-testid="request-detail">
      <div className="flex flex-col gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="text-h2">{m.dataRights.kinds[r.kind]}</h3>
          <RequestStatusTag status={r.status} />
          {r.patient_restricted ? <StatusTag tone="neutral">{m.dataRights.restricted}</StatusTag> : null}
        </div>
        <p className="text-dense text-ink-2">
          {r.patient_name ?? m.common.unknown}
          {r.patient_uhid ? <span className="ml-2 font-mono text-micro text-ink-3">{r.patient_uhid}</span> : null}
        </p>
      </div>
      <Facts
        items={[
          [m.dataRights.colReceived, formatDateTime(r.received_at, tag)],
          [
            m.dataRights.colDue,
            <span key="due" className="flex flex-col gap-0.5">
              <DueCell request={r} />
              <span className="text-micro text-ink-3">{r.due_basis === "dpdp_rule_14_3" ? m.dataRights.dueRule : m.dataRights.duePolicy}</span>
            </span>,
          ],
          [m.dataRights.requester, [requester, r.requester_contact].filter(Boolean).join(" · ")],
          [m.dataRights.verifiedBy, m.dataRights.methods[r.verification_method]],
          ...(r.details ? ([[m.dataRights.details, <span key="d" className="whitespace-pre-wrap">{r.details}</span>]] as [string, React.ReactNode][]) : []),
          ...(nominee ? ([[m.dataRights.nominee, [nominee.name, nominee.relationship, nominee.contact].filter(Boolean).join(" · ")]] as [string, React.ReactNode][]) : []),
          ...(corrections.length > 0
            ? ([
                [
                  m.dataRights.corrections,
                  <ul key="c" className="flex flex-col gap-1">
                    {corrections.map((c, i) => (
                      <li key={i}>
                        {c.field ?? ""}
                        {c.requested_value ? ` → ${c.requested_value}` : ""}
                        {c.item_id ? <span className="ml-1 font-mono text-micro text-ink-3">{c.item_id.slice(0, 8)}</span> : null}
                      </li>
                    ))}
                  </ul>,
                ],
              ] as [string, React.ReactNode][])
            : []),
          ...(r.resolution ? ([[m.dataRights.resolution, <span key="res" className="whitespace-pre-wrap">{r.resolution}</span>]] as [string, React.ReactNode][]) : []),
          ...(r.retention_until ? ([[m.dataRights.restricted, t(m.dataRights.retentionUntil, { date: formatDate(r.retention_until, tag) })]] as [string, React.ReactNode][]) : []),
        ]}
      />
      {r.kind === "access" && r.status === "fulfilled" && r.patient_id ? <ExportPanel id={r.id} /> : null}
      {r.status === "received" || r.status === "in_review" ? <Decide request={r} /> : null}
      <Trail request={r} />
    </div>
  );
}

function ExportPanel({ id }: { id: string }) {
  const { m } = useI18n();
  return (
    <section aria-labelledby="exp-h" className="flex flex-col gap-2 rounded-card border border-line bg-sunken p-4">
      <h3 id="exp-h" className="text-h3">
        {m.dataRights.exportTitle}
      </h3>
      <p className="text-dense text-ink-2">{m.dataRights.exportHint}</p>
      <div className="flex flex-wrap gap-2">
        <a href={exportHtmlUrl(id)} target="_blank" rel="noopener" className="inline-flex h-control items-center gap-2 rounded-control border border-control bg-surface px-3 text-dense font-medium text-ink hover:bg-sunken">
          <Printer aria-hidden className="size-4" />
          {m.dataRights.exportPrint}
        </a>
        <a href={exportJsonUrl(id)} download={`data-request-${id.slice(0, 8)}.json`} className="inline-flex h-control items-center gap-2 rounded-control border border-control bg-surface px-3 text-dense font-medium text-ink hover:bg-sunken">
          <Download aria-hidden className="size-4" />
          {m.dataRights.exportJson}
        </a>
      </div>
    </section>
  );
}

type Decision = "fulfilled" | "rejected";

/** The next step. Reasons are validated only after a submit attempt. */
function Decide({ request }: { request: DataRequestDetail }) {
  const { m, t, tag } = useI18n();
  const toast = useToast();
  const move = useTransitionRequest(request.id);
  const [decision, setDecision] = useState<Decision>("fulfilled");
  const [note, setNote] = useState("");
  const [itemIds, setItemIds] = useState(() =>
    (request.payload?.corrections ?? []).map((c) => c.item_id).filter(Boolean).join("\n"),
  );
  const [legalHold, setLegalHold] = useState(false);
  const [tried, setTried] = useState(false);
  const [confirming, setConfirming] = useState(false);

  if (request.status === "received") {
    return (
      <section aria-labelledby="next-h" className="flex flex-col gap-3 border-t border-line pt-4">
        <h3 id="next-h" className="sr-only">
          {m.dataRights.startReview}
        </h3>
        {move.error ? <p role="alert" className="text-dense text-critical">{errorText(move.error, m)}</p> : null}
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" busy={move.isPending} onClick={() => move.mutate({ to_status: "in_review" })}>
            {m.dataRights.startReview}
          </Button>
        </div>
        <RejectInline request={request} />
      </section>
    );
  }

  const ids = itemIds.split(/[\s,]+/).map((s) => s.trim()).filter(Boolean);
  const needsNote = decision === "rejected" || request.kind === "grievance";
  const noteError = tried && needsNote && note.trim().length < 3
    ? decision === "rejected" ? m.dataRights.reasonRequired : m.dataRights.resolutionRequired
    : null;
  const itemsError = tried && decision === "fulfilled" && request.kind === "correction" && ids.length === 0 ? m.dataRights.itemsRequired : null;

  const send = () => {
    move.mutate(
      {
        to_status: decision,
        note: note.trim() || null,
        ...(request.kind === "correction" && decision === "fulfilled" ? { corrected_item_ids: ids } : {}),
        ...(request.kind === "erasure" && decision === "fulfilled" ? { legal_hold: legalHold } : {}),
      },
      {
        onSuccess: (res) => {
          setConfirming(false);
          const until = res.request.retention_until;
          toast.notify(m.dataRights.done, until ? t(m.dataRights.retentionUntil, { date: formatDate(until, tag) }) : undefined);
        },
        onError: () => setConfirming(false),
      },
    );
  };

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    setTried(true);
    if ((needsNote && note.trim().length < 3) || (decision === "fulfilled" && request.kind === "correction" && ids.length === 0)) {
      const first = (e.currentTarget as HTMLFormElement).querySelector<HTMLElement>("[aria-invalid='true']");
      first?.focus();
      return;
    }
    if (decision === "fulfilled" && request.kind === "erasure") {
      setConfirming(true);
      return;
    }
    send();
  };

  const noteLabel = decision === "rejected" ? m.dataRights.reasonLabel : request.kind === "grievance" ? m.dataRights.resolutionLabel : m.dataRights.noteLabel;
  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4 border-t border-line pt-4" aria-labelledby="decide-h">
      <h3 id="decide-h" className="text-h3">
        {m.dataRights.fulfil} / {m.dataRights.rejectAction}
      </h3>
      <Segmented<Decision>
        aria-label={m.dataRights.colStatus}
        value={decision}
        onValueChange={(d) => {
          setDecision(d);
          setTried(false);
        }}
        options={[
          { value: "fulfilled", label: m.dataRights.fulfil },
          { value: "rejected", label: m.dataRights.rejectAction },
        ]}
      />
      {decision === "fulfilled" && request.kind === "correction" ? (
        <Field label={m.dataRights.itemsLabel} hint={m.dataRights.itemsHint} error={itemsError} required>
          <Textarea value={itemIds} onChange={(e) => setItemIds(e.target.value)} rows={3} className="font-mono text-micro" spellCheck={false} />
        </Field>
      ) : null}
      {decision === "fulfilled" && request.kind === "erasure" ? (
        <div className="flex flex-col gap-2 rounded-control border border-warning/40 bg-warning-surface px-3 py-2">
          <p className="text-dense">{m.dataRights.erasureWarning}</p>
          <Checkbox checked={legalHold} onCheckedChange={setLegalHold}>
            {m.dataRights.legalHold}
          </Checkbox>
        </div>
      ) : null}
      <Field label={noteLabel} error={noteError} required={needsNote}>
        <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={3} maxLength={2000} />
      </Field>
      {move.error ? (
        <p role="alert" className="rounded-control border border-warning/40 bg-warning-surface px-3 py-2 text-dense">
          {errorText(move.error, m)}
        </p>
      ) : null}
      <div className="flex justify-end">
        <Button type="submit" variant={decision === "rejected" ? "secondary" : "primary"} busy={move.isPending && !confirming}>
          {decision === "rejected" ? m.dataRights.rejectAction : m.dataRights.fulfil}
        </Button>
      </div>
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={m.dataRights.confirmErasure}
        body={m.dataRights.erasureWarning}
        confirmLabel={m.dataRights.confirmErasure}
        onConfirm={send}
        busy={move.isPending}
      />
    </form>
  );
}

/** A request can be refused straight from "received" (e.g. identity not proven). */
function RejectInline({ request }: { request: DataRequestDetail }) {
  const { m } = useI18n();
  const move = useTransitionRequest(request.id);
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const [tried, setTried] = useState(false);
  if (!open) {
    return (
      <Button variant="quiet" className="self-start" onClick={() => setOpen(true)}>
        {m.dataRights.rejectAction}
      </Button>
    );
  }
  return (
    <form
      noValidate
      className="flex flex-col gap-3"
      onSubmit={(e) => {
        e.preventDefault();
        setTried(true);
        if (note.trim().length < 3) return;
        move.mutate({ to_status: "rejected", note: note.trim() });
      }}
    >
      <Field label={m.dataRights.reasonLabel} error={tried && note.trim().length < 3 ? m.dataRights.reasonRequired : null} required>
        <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={2000} autoFocus />
      </Field>
      <div className="flex justify-end gap-2">
        <Button onClick={() => setOpen(false)}>{m.common.cancel}</Button>
        <Button type="submit" busy={move.isPending}>
          {m.dataRights.rejectAction}
        </Button>
      </div>
    </form>
  );
}

function Trail({ request }: { request: DataRequestDetail }) {
  const { m, tag } = useI18n();
  const addNote = useRequestNote(request.id);
  const [note, setNote] = useState("");
  return (
    <section aria-labelledby="trail-h" className="flex flex-col gap-3 border-t border-line pt-4">
      <h3 id="trail-h" className="text-h3">
        {m.dataRights.trail}
      </h3>
      <ol className="flex flex-col gap-2 border-l-2 border-line pl-4" data-testid="request-trail">
        {request.events.map((e, i) => (
          <li key={i} className="flex flex-col gap-0.5 text-dense">
            <span className="flex flex-wrap items-baseline gap-x-2">
              <span className="font-medium">{(m.dataRights.events as Record<string, string>)[e.event] ?? e.event}</span>
              <time dateTime={e.at} className="tabular text-micro text-ink-3">
                {formatDateTime(e.at, tag)}
              </time>
              {e.actor_role ? <span className="text-micro text-ink-3">{(m.roles as Record<string, string>)[e.actor_role] ?? e.actor_role}</span> : null}
            </span>
            {e.note ? <span className="whitespace-pre-wrap text-ink-2">{e.note}</span> : null}
          </li>
        ))}
      </ol>
      <form
        className="flex flex-col gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (!note.trim()) return;
          addNote.mutate(note.trim(), { onSuccess: () => setNote("") });
        }}
      >
        <Field label={m.dataRights.noteLabel}>
          <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={2000} />
        </Field>
        <Button type="submit" size="sm" className="self-end" busy={addNote.isPending} disabled={!note.trim()}>
          {m.dataRights.addNote}
        </Button>
      </form>
    </section>
  );
}
