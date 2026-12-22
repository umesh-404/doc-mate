"use client";

import { Plus } from "lucide-react";
import { useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Dialog } from "@/components/ui/Dialog";
import { Field, Input, Textarea } from "@/components/ui/Field";
import { Segmented } from "@/components/ui/Segmented";
import { Select } from "@/components/ui/Select";
import { Sheet } from "@/components/ui/Sheet";
import { SkeletonText } from "@/components/ui/Skeleton";
import { EmptyState, QueryErrorState } from "@/components/ui/States";
import { StatusTag, type StatusTone } from "@/components/ui/StatusTag";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/Table";
import { ApiError } from "@/lib/api/client";
import {
  OBLIGATION_FIELD,
  type Incident,
  type IncidentDetail as IncidentDetailT,
  type IncidentStatus,
  type NotificationDue,
  type Obligation,
  type Severity,
} from "@/lib/api/compliance";
import { formatDateTime, formatRelative } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { useCreateIncident, useIncident, useIncidentMeta, useIncidents, useNotificationsDue, useUpdateIncident } from "@/lib/queries";
import { Page, PageHeader } from "./PageHeader";

type Messages = ReturnType<typeof useI18n>["m"];

const SEVERITY_TONE: Record<Severity, StatusTone> = { low: "neutral", medium: "info", high: "warning", critical: "critical" };
const STATUS_TONE: Record<IncidentStatus, StatusTone> = { open: "warning", contained: "info", closed: "neutral" };

function categoryLabel(m: Messages, code: string): string {
  return (m.incidents.categories as Record<string, string>)[code] ?? code;
}

/** Deadline as words: "Due in 3 hours", "Overdue: was due 2 hours ago", "Without delay". */
function Deadline({ ob }: { ob: Obligation }) {
  const { m, t, tag } = useI18n();
  if (ob.done && ob.done_at) {
    return (
      <StatusTag size="sm" tone={ob.late ? "warning" : "normal"}>
        {t(ob.late ? m.incidents.doneLate : m.incidents.doneAt, { date: formatDateTime(ob.done_at, tag) })}
      </StatusTag>
    );
  }
  if (!ob.due_at) {
    return (
      <StatusTag size="sm" tone="critical">
        {m.incidents.withoutDelay}
      </StatusTag>
    );
  }
  const when = formatRelative(ob.due_at, tag);
  return (
    <time dateTime={ob.due_at} title={formatDateTime(ob.due_at, tag)} className={ob.overdue ? "font-medium text-critical" : "tabular text-ink-2"}>
      {ob.overdue ? t(m.incidents.overdueBy, { when }) : t(m.incidents.dueIn, { when })}
    </time>
  );
}

export function IncidentsScreen() {
  const { m } = useI18n();
  const incidents = useIncidents();
  const [creating, setCreating] = useState(false);
  const [openId, setOpenId] = useState<string | null>(null);
  return (
    <Page wide>
      <PageHeader
        meta={m.admin.title}
        title={m.incidents.title}
        description={m.incidents.intro}
        actions={
          <Button variant="primary" onClick={() => setCreating(true)}>
            <Plus aria-hidden />
            {m.incidents.add}
          </Button>
        }
      />
      <DuePanel onOpen={setOpenId} />
      {incidents.isPending ? <SkeletonText lines={5} /> : null}
      {incidents.error ? <QueryErrorState error={incidents.error} onRetry={() => void incidents.refetch()} /> : null}
      {incidents.data?.length === 0 ? <EmptyState title={m.incidents.empty} /> : null}
      {incidents.data && incidents.data.length > 0 ? <IncidentTable rows={incidents.data} onOpen={setOpenId} /> : null}
      <p className="text-micro text-ink-3">{m.incidents.contacts}</p>
      <Dialog open={creating} onOpenChange={setCreating} title={m.incidents.add} description={m.incidents.dueIntro} size="md">
        {creating ? (
          <CreateForm
            onDone={(id) => {
              setCreating(false);
              if (id) setOpenId(id);
            }}
          />
        ) : null}
      </Dialog>
      <Sheet open={openId !== null} onOpenChange={(o) => (!o ? setOpenId(null) : undefined)} title={m.incidents.colTitle}>
        {openId ? <IncidentDetail id={openId} /> : null}
      </Sheet>
    </Page>
  );
}

/** What must be sent next, soonest first. Overdue rows lead with the critical tone. */
function DuePanel({ onOpen }: { onOpen: (id: string) => void }) {
  const { m } = useI18n();
  const due = useNotificationsDue();
  const rows = [...(due.data ?? [])].sort(order);
  return (
    <section aria-labelledby="due-h" className="flex flex-col gap-3 rounded-card border border-line bg-surface p-4" data-testid="notifications-due">
      <div className="flex flex-col gap-1">
        <h2 id="due-h" className="text-h2">
          {m.incidents.dueTitle}
        </h2>
        <p className="max-w-prose text-dense text-ink-2">{m.incidents.dueIntro}</p>
      </div>
      {due.isPending ? <SkeletonText lines={2} /> : null}
      {due.error ? <QueryErrorState error={due.error} onRetry={() => void due.refetch()} /> : null}
      {due.data && rows.length === 0 ? <p className="text-dense text-ink-2">{m.incidents.dueEmpty}</p> : null}
      {rows.length > 0 ? (
        <ul className="divide-y divide-line rounded-control border border-line">
          {rows.map((d) => (
            <li
              key={`${d.incident_id}-${d.obligation}`}
              className={`flex flex-wrap items-center justify-between gap-x-4 gap-y-1 px-3 py-2 ${d.overdue || !d.due_at ? "bg-critical-surface/50" : ""}`}
            >
              <span className="flex min-w-0 flex-col">
                <span className="text-dense font-medium">{m.incidents.obligations[d.obligation]}</span>
                <button type="button" className="truncate text-left text-micro text-ink-2 underline-offset-2 hover:underline" onClick={() => onOpen(d.incident_id)}>
                  {d.title}
                </button>
              </span>
              <span className="text-dense">
                <Deadline ob={d} />
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}

function order(a: NotificationDue, b: NotificationDue): number {
  const rank = (d: NotificationDue) => (d.overdue || !d.due_at ? 0 : 1);
  if (rank(a) !== rank(b)) return rank(a) - rank(b);
  return (a.due_at ?? "").localeCompare(b.due_at ?? "");
}

function nextOpen(i: Incident): Obligation | undefined {
  return i.obligations.filter((o) => !o.done).sort((a, b) => (a.due_at ?? "").localeCompare(b.due_at ?? ""))[0];
}

function IncidentTable({ rows, onOpen }: { rows: Incident[]; onOpen: (id: string) => void }) {
  const { m, tag } = useI18n();
  return (
    <div className="overflow-x-auto rounded-card border border-line bg-surface">
      <Table caption={m.incidents.title}>
        <THead>
          <TR>
            <TH>{m.incidents.colTitle}</TH>
            <TH>{m.incidents.colSeverity}</TH>
            <TH className="max-md:hidden">{m.incidents.colDetected}</TH>
            <TH>{m.incidents.colStatus}</TH>
            <TH className="max-sm:hidden">{m.incidents.colNext}</TH>
          </TR>
        </THead>
        <TBody>
          {rows.map((i) => {
            const next = i.status === "closed" ? undefined : nextOpen(i);
            return (
              <TR key={i.id}>
                <TD>
                  <button type="button" onClick={() => onOpen(i.id)} className="flex min-h-target flex-col items-start text-left hover:underline">
                    <span className="font-medium text-ink">{i.title}</span>
                    <span className="text-micro text-ink-3">
                      {categoryLabel(m, i.category)}
                      {i.personal_data_breach ? ` · ${m.incidents.breach}` : ""}
                    </span>
                  </button>
                </TD>
                <TD>
                  <StatusTag size="sm" tone={SEVERITY_TONE[i.severity]}>
                    {m.incidents.severities[i.severity]}
                  </StatusTag>
                </TD>
                <TD className="tabular whitespace-nowrap text-ink-2 max-md:hidden">{formatDateTime(i.detected_at, tag)}</TD>
                <TD>
                  <StatusTag size="sm" tone={STATUS_TONE[i.status]}>
                    {m.incidents.statuses[i.status]}
                  </StatusTag>
                </TD>
                <TD className="max-sm:hidden">
                  {next ? (
                    <span className="flex flex-col items-start gap-0.5">
                      <span className="text-micro text-ink-3">{m.incidents.obligations[next.obligation]}</span>
                      <Deadline ob={next} />
                    </span>
                  ) : (
                    "—"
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

/** `<input type="datetime-local">` value for an instant, in the browser's zone. */
function toLocalInput(d: Date): string {
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function CreateForm({ onDone }: { onDone: (id: string | null) => void }) {
  const { m } = useI18n();
  const meta = useIncidentMeta();
  const create = useCreateIncident();
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");
  const [category, setCategory] = useState<string | null>(null);
  const [severity, setSeverity] = useState<Severity>("medium");
  const [detected, setDetected] = useState("");
  const [breach, setBreach] = useState(false);
  const [affected, setAffected] = useState("");
  const [tried, setTried] = useState(false);
  const formRef = useRef<HTMLFormElement>(null);
  // "Now" as of opening the form, refreshed on every submit attempt.
  const [now, setNow] = useState(() => Date.now());
  const max = toLocalInput(new Date(now));
  const detectedDate = detected ? new Date(detected) : null;
  const isFuture = (at: number) => Boolean(detectedDate && detectedDate.getTime() > at + 60_000);
  const errors = {
    title: title.trim().length < 3 ? m.incidents.titleRequired : null,
    category: !category ? m.incidents.categoryRequired : null,
    detected: isFuture(now) ? m.incidents.futureTime : null,
  };
  const show = (e: string | null) => (tried ? e : null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setTried(true);
    const at = Date.now();
    setNow(at);
    if (errors.title || errors.category || isFuture(at)) {
      requestAnimationFrame(() => formRef.current?.querySelector<HTMLElement>("[aria-invalid='true']")?.focus());
      return;
    }
    try {
      const created = await create.mutateAsync({
        title: title.trim(),
        description: description.trim() || null,
        category: category!,
        severity,
        detected_at: detectedDate ? detectedDate.toISOString() : null,
        personal_data_breach: breach,
        affected_principals_estimate: breach && affected ? Number(affected) : null,
      });
      onDone(created.id);
    } catch {
      /* shown below */
    }
  };

  return (
    <form ref={formRef} onSubmit={submit} noValidate className="flex flex-col gap-4">
      <Field label={m.incidents.fieldTitle} required error={show(errors.title)}>
        <Input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={200} autoComplete="off" autoFocus />
      </Field>
      <Field label={m.incidents.fieldCategory} required error={show(errors.category)}>
        <Select<string>
          value={category}
          onValueChange={setCategory}
          options={(meta.data?.categories ?? []).map((c) => ({ value: c, label: categoryLabel(m, c) }))}
        />
      </Field>
      <Field label={m.incidents.fieldSeverity}>
        <Segmented<Severity>
          value={severity}
          onValueChange={setSeverity}
          options={(["low", "medium", "high", "critical"] as Severity[]).map((s) => ({ value: s, label: m.incidents.severities[s] }))}
        />
      </Field>
      <Field label={m.incidents.fieldDetected} hint={m.incidents.fieldDetectedHint} error={show(errors.detected)}>
        <Input type="datetime-local" value={detected} max={max} onChange={(e) => setDetected(e.target.value)} />
      </Field>
      <Checkbox checked={breach} onCheckedChange={setBreach}>
        {m.incidents.fieldBreach}
      </Checkbox>
      {breach ? (
        <Field label={m.incidents.fieldAffected}>
          <Input type="number" inputMode="numeric" min={0} value={affected} onChange={(e) => setAffected(e.target.value)} className="w-40" />
        </Field>
      ) : null}
      <Field label={m.incidents.fieldDescription}>
        <Textarea value={description} onChange={(e) => setDescription(e.target.value)} rows={3} maxLength={5000} />
      </Field>
      {create.error ? (
        <p role="alert" className="rounded-control border border-warning/40 bg-warning-surface px-3 py-2 text-dense">
          {create.error instanceof ApiError ? `${m.dataRights.errors.generic} (${create.error.status} ${create.error.code})` : m.dataRights.errors.generic}
        </p>
      ) : null}
      <div className="flex justify-end gap-2 border-t border-line pt-4">
        <Button onClick={() => onDone(null)}>{m.common.cancel}</Button>
        <Button type="submit" variant="primary" busy={create.isPending}>
          {m.incidents.create}
        </Button>
      </div>
    </form>
  );
}

function IncidentDetail({ id }: { id: string }) {
  const { m, tag } = useI18n();
  const detail = useIncident(id);
  const update = useUpdateIncident(id);
  if (detail.isPending) return <div className="p-5"><SkeletonText lines={6} /></div>;
  if (detail.error) return <div className="p-5"><QueryErrorState error={detail.error} onRetry={() => void detail.refetch()} /></div>;
  const i = detail.data;
  return (
    <div className="flex flex-col gap-6 px-5 py-4" data-testid="incident-detail">
      <div className="flex flex-col gap-2">
        <h3 className="text-h2">{i.title}</h3>
        <div className="flex flex-wrap items-center gap-2">
          <StatusTag tone={SEVERITY_TONE[i.severity]}>{m.incidents.severities[i.severity]}</StatusTag>
          <StatusTag tone={STATUS_TONE[i.status]}>{m.incidents.statuses[i.status]}</StatusTag>
          {i.personal_data_breach ? <StatusTag tone="critical">{m.incidents.breach}</StatusTag> : null}
        </div>
        <p className="text-dense text-ink-2">
          {categoryLabel(m, i.category)} · {m.incidents.colDetected} {formatDateTime(i.detected_at, tag)}
        </p>
        {i.description ? <p className="whitespace-pre-wrap text-dense">{i.description}</p> : null}
      </div>
      <section aria-labelledby="ob-h" className="flex flex-col gap-2">
        <h3 id="ob-h" className="text-h3">
          {m.incidents.dueTitle}
        </h3>
        <ul className="flex flex-col gap-3">
          {i.obligations.map((ob) => (
            <ObligationRow key={ob.obligation} incident={i} ob={ob} />
          ))}
        </ul>
      </section>
      {i.status !== "closed" ? (
        <div className="flex flex-wrap gap-2 border-t border-line pt-4">
          {i.status === "open" ? (
            <Button busy={update.isPending} onClick={() => update.mutate({ status: "contained" })}>
              {m.incidents.markContained}
            </Button>
          ) : null}
          <Button busy={update.isPending} onClick={() => update.mutate({ status: "closed" })}>
            {m.incidents.close}
          </Button>
        </div>
      ) : null}
      <section aria-labelledby="itrail-h" className="flex flex-col gap-2 border-t border-line pt-4">
        <h3 id="itrail-h" className="text-h3">
          {m.incidents.trail}
        </h3>
        <ol className="flex flex-col gap-1.5 border-l-2 border-line pl-4">
          {i.events.map((e, n) => (
            <li key={n} className="text-dense">
              <span className="font-medium">{e.event === "created" ? m.incidents.events.created : e.event === "note" ? m.incidents.events.note : m.incidents.events.updated}</span>{" "}
              <time dateTime={e.at} className="tabular text-micro text-ink-3">
                {formatDateTime(e.at, tag)}
              </time>
              {e.note ? <span className="block whitespace-pre-wrap text-ink-2">{e.note}</span> : null}
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}

/** One obligation: its deadline and, while open, "record as done" with an optional reference. */
function ObligationRow({ incident, ob }: { incident: IncidentDetailT; ob: Obligation }) {
  const { m } = useI18n();
  const update = useUpdateIncident(incident.id);
  const [reference, setReference] = useState("");
  const field = OBLIGATION_FIELD[ob.obligation];
  return (
    <li className="flex flex-col gap-2 rounded-control border border-line p-3" data-obligation={ob.obligation}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="flex flex-col">
          <span className="text-dense font-medium">{m.incidents.obligations[ob.obligation]}</span>
          <span className="text-micro text-ink-3">{ob.due_rule}</span>
        </span>
        <Deadline ob={ob} />
      </div>
      {!ob.done && incident.status !== "closed" ? (
        <form
          className="flex flex-wrap items-end gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            update.mutate({
              [field.at]: new Date().toISOString(),
              ...(field.ref && reference.trim() ? { [field.ref]: reference.trim() } : {}),
            });
          }}
        >
          {field.ref ? (
            <Field label={m.incidents.reference} className="min-w-40 flex-1">
              <Input value={reference} onChange={(e) => setReference(e.target.value)} maxLength={64} autoComplete="off" />
            </Field>
          ) : null}
          <Button type="submit" size="sm" variant="primary" busy={update.isPending}>
            {m.incidents.markDone}
          </Button>
        </form>
      ) : null}
    </li>
  );
}
