"use client";

import { Menu } from "@base-ui/react/menu";
import { useQueries } from "@tanstack/react-query";
import { ChevronDown, FileUp, Megaphone, Play, Plus, Square, Ticket } from "lucide-react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMemo, useRef, useState } from "react";
import { sexLabel } from "@/components/clinical/IdentityBar";
import { ChooseContextPrompt } from "@/components/shell/ContextSwitcher";
import { Button, ButtonLink } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Field, Input } from "@/components/ui/Field";
import { SkeletonText } from "@/components/ui/Skeleton";
import { EmptyState, QueryErrorState } from "@/components/ui/States";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/Table";
import { useToast } from "@/components/ui/Toast";
import { ApiError } from "@/lib/api/client";
import {
  canTransition,
  getDepartmentQueue,
  VISIT_STATUSES,
  type QueueItem,
  type Visit,
  type VisitStatus,
} from "@/lib/api/platform";
import { formatDate, formatRelative, formatTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { qk, useDepartmentQueue, useVisitStatus, useWorklist } from "@/lib/queries";
import { moveFocus, useShortcuts } from "@/lib/shortcuts";
import { useSession } from "@/lib/session";
import { cn } from "@/lib/utils";
import { useWorkContext } from "@/lib/work-context";
import { Page, PageHeader } from "./PageHeader";
import { ImportDialog, TokenLabel, VisitDialog, VisitStatusTag } from "./Visits";

const TODAY = "today";

/** Reception may not start or finish a consult (403 doctor_required). */
const RECEPTION_MOVES: VisitStatus[] = ["called", "waiting", "no_show", "cancelled"];
const DOCTOR_MOVES: VisitStatus[] = ["called", "in_consult", "done", "waiting", "no_show"];

function useCounts(items: { status: VisitStatus }[]) {
  return useMemo(() => {
    const c = Object.fromEntries(VISIT_STATUSES.map((s) => [s, 0])) as Record<VisitStatus, number>;
    for (const e of items) c[e.status] += 1;
    return c;
  }, [items]);
}

function StatusFilter({
  counts,
  total,
  value,
  onChange,
}: {
  counts: Record<VisitStatus, number>;
  total: number;
  value: VisitStatus | "all";
  onChange: (v: VisitStatus | "all") => void;
}) {
  const { m } = useI18n();
  return (
    <div role="group" aria-label={m.queue.status} className="flex flex-wrap gap-px overflow-hidden rounded-card border border-line bg-line">
      {(["all", ...VISIT_STATUSES] as const).map((s) => (
        <button
          key={s}
          type="button"
          aria-pressed={value === s}
          onClick={() => onChange(s)}
          className={cn(
            "flex min-w-[6.5rem] flex-1 flex-col items-start gap-0.5 bg-surface px-3 py-2 text-left hover:bg-sunken",
            value === s && "bg-primary-wash [box-shadow:inset_0_-2px_0_var(--primary)]",
          )}
        >
          <span className="text-label text-ink-2">{s === "all" ? m.queue.all : m.visit.status[s]}</span>
          <span className="tabular font-mono text-h2 text-ink">{s === "all" ? total : counts[s]}</span>
        </button>
      ))}
    </div>
  );
}

function ageSex(item: Pick<QueueItem, "age" | "sex">, m: ReturnType<typeof useI18n>["m"], t: ReturnType<typeof useI18n>["t"]) {
  return [item.age !== null && item.age !== undefined ? t(m.common.yearsShort, { age: item.age }) : null, sexLabel(item.sex, m)]
    .filter(Boolean)
    .join(" · ");
}

/* ------------------------------------------------------------------ */
/* Row actions: only the moves the role and the current status allow    */
/* ------------------------------------------------------------------ */

function moveLabel(to: VisitStatus, from: VisitStatus, m: ReturnType<typeof useI18n>["m"]): string {
  if (to === "waiting") return from === "no_show" ? m.visit.moves.arrived : m.visit.moves.backToWaiting;
  return m.visit.moves[to as Exclude<VisitStatus, "waiting">];
}

export function VisitActions({
  visitId,
  status,
  moves,
  primary,
  onMoved,
  label,
}: {
  visitId: string;
  status: VisitStatus;
  moves: VisitStatus[];
  primary: VisitStatus | null;
  onMoved?: (v: Visit) => void;
  /** Accessible context, e.g. the token label. */
  label: string;
}) {
  const { m, t } = useI18n();
  const { notify } = useToast();
  const mutation = useVisitStatus();
  const [cancelOpen, setCancelOpen] = useState(false);
  const allowed = moves.filter((s) => canTransition(status, s));
  if (allowed.length === 0) return null;
  const main = primary && allowed.includes(primary) ? primary : null;
  const rest = allowed.filter((s) => s !== main);

  const move = async (to: VisitStatus, reason?: string) => {
    try {
      const v = await mutation.mutateAsync({ visitId, status: to, reason });
      onMoved?.(v);
    } catch (err) {
      const code = err instanceof ApiError ? err.code : "";
      notify(
        (m.visit.errors as Record<string, string>)[code] ?? m.visit.errors.generic,
        err instanceof ApiError ? `${err.status} ${err.code}` : undefined,
      );
    }
  };

  const Icon = main === "called" ? Megaphone : main === "in_consult" ? Play : main === "done" ? Square : null;
  return (
    <span className="flex items-center justify-end gap-1">
      {main ? (
        <Button
          size="sm"
          variant={main === "called" || main === "in_consult" ? "primary" : "secondary"}
          busy={mutation.isPending}
          onClick={() => void move(main)}
          aria-label={`${moveLabel(main, status, m)} ${label}`}
        >
          {Icon ? <Icon aria-hidden /> : null}
          {moveLabel(main, status, m)}
        </Button>
      ) : null}
      {rest.length > 0 ? (
        <Menu.Root>
          <Menu.Trigger
            // The accessible name starts with the visible word (WCAG 2.5.3).
            aria-label={main ? t(m.visit.moreActions, { token: label }) : `${m.visit.change}: ${t(m.visit.moreActions, { token: label })}`}
            className="inline-flex min-h-target h-8 items-center gap-1 rounded-control border border-transparent px-2 text-dense text-ink-2 hover:bg-sunken hover:text-ink data-popup-open:bg-sunken pointer-coarse:h-control"
          >
            {main ? null : m.visit.change}
            <ChevronDown aria-hidden className="size-4" />
          </Menu.Trigger>
          <Menu.Portal>
            <Menu.Positioner sideOffset={4} align="end" className="z-50">
              <Menu.Popup className="min-w-48 rounded-control border border-line bg-surface py-1 shadow-overlay outline-none">
                {rest.map((s) => (
                  <Menu.Item
                    key={s}
                    onClick={() => (s === "cancelled" ? setCancelOpen(true) : void move(s))}
                    className={cn(
                      "flex min-h-target cursor-default items-center px-3 py-2 text-dense outline-none data-highlighted:bg-primary-wash",
                      s === "cancelled" ? "text-critical" : "text-ink",
                    )}
                  >
                    {moveLabel(s, status, m)}
                  </Menu.Item>
                ))}
              </Menu.Popup>
            </Menu.Positioner>
          </Menu.Portal>
        </Menu.Root>
      ) : null}
      <CancelDialog
        open={cancelOpen}
        onOpenChange={setCancelOpen}
        label={label}
        busy={mutation.isPending}
        onCancel={async (reason) => {
          await move("cancelled", reason);
          setCancelOpen(false);
        }}
      />
    </span>
  );
}

function CancelDialog({
  open,
  onOpenChange,
  label,
  busy,
  onCancel,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  label: string;
  busy: boolean;
  onCancel: (reason: string) => void;
}) {
  const { m, t } = useI18n();
  const [reason, setReason] = useState("");
  const [tried, setTried] = useState(false);
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title={t(m.visit.cancelTitle, { token: label })} description={m.visit.cancelBody} size="sm">
      <form
        noValidate
        className="flex flex-col gap-4"
        onSubmit={(e) => {
          e.preventDefault();
          setTried(true);
          if (reason.trim().length < 3) return;
          onCancel(reason.trim());
        }}
      >
        <Field label={m.visit.cancelReason} error={tried && reason.trim().length < 3 ? m.visit.reasonTooShort : null} required>
          <Input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={255} />
        </Field>
        <div className="flex justify-end gap-2">
          <Button onClick={() => onOpenChange(false)}>{m.visit.keep}</Button>
          <Button type="submit" variant="danger" busy={busy}>
            {m.visit.moves.cancelled}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

/* ------------------------------------------------------------------ */
/* Reception: the department's queue in token order                    */
/* ------------------------------------------------------------------ */

export function ReceptionQueue() {
  const { m, t, tag } = useI18n();
  const router = useRouter();
  const { current, needsChoice, loading, error: ctxError } = useWorkContext();
  const queue = useDepartmentQueue(current?.department.id ?? null, TODAY);
  const [filter, setFilter] = useState<VisitStatus | "all">("all");
  const [visitOpen, setVisitOpen] = useState(false);
  const [importOpen, setImportOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useShortcuts({
    j: () => moveFocus(ref.current, 1),
    k: () => moveFocus(ref.current, -1),
    n: () => router.push("/reception/patients/new"),
    v: () => current && setVisitOpen(true),
  });

  const items = useMemo(() => queue.data?.items ?? [], [queue.data]);
  const counts = useCounts(items);
  const shown = filter === "all" ? items : items.filter((e) => e.status === filter);

  return (
    <Page wide>
      <PageHeader
        meta={formatDate(new Date(), tag)}
        title={current ? t(m.queue.titleFor, { department: current.department.name }) : m.queue.title}
        actions={
          current ? (
            <>
              <Button onClick={() => setImportOpen(true)}>
                <FileUp aria-hidden />
                {m.importCsv.open}
              </Button>
              <ButtonLink href="/reception/patients/new">
                <Plus aria-hidden />
                {m.header.navNewPatient}
              </ButtonLink>
              <Button variant="primary" onClick={() => setVisitOpen(true)}>
                <Ticket aria-hidden />
                {m.visit.newTitle}
              </Button>
            </>
          ) : null
        }
      />
      {ctxError ? <QueryErrorState error={ctxError} /> : null}
      {needsChoice || (!loading && !current) ? <ChooseContextPrompt /> : null}
      {queue.error ? <QueryErrorState error={queue.error} onRetry={() => void queue.refetch()} /> : null}
      {current && queue.isPending ? <SkeletonText lines={6} /> : null}
      {current && queue.data ? (
        <>
          <StatusFilter counts={counts} total={items.length} value={filter} onChange={setFilter} />
          {items.length === 0 ? <EmptyState title={m.queue.emptyTitle} body={m.queue.empty} /> : null}
          {shown.length > 0 ? (
            <div ref={ref} className="overflow-x-auto rounded-card border border-line bg-surface">
              <Table caption={m.queue.title}>
                <THead>
                  <TR>
                    <TH>{m.queue.token}</TH>
                    <TH>{m.queue.patient}</TH>
                    <TH className="max-sm:hidden">{m.queue.arrived}</TH>
                    <TH>{m.queue.status}</TH>
                    <TH className="max-lg:hidden">{m.queue.reason}</TH>
                    <TH className="text-right">
                      <span className="sr-only">{m.queue.actions}</span>
                    </TH>
                  </TR>
                </THead>
                <TBody>
                  {shown.map((e) => (
                    <TR key={e.visit_id} className={cn(e.status === "done" || e.status === "cancelled" ? "text-ink-3" : undefined)}>
                      <TD className="whitespace-nowrap">
                        <TokenLabel label={e.token_label} />
                      </TD>
                      <TD className="min-w-[12rem]">
                        <Link href={`/reception/patients/${e.patient_id}`} data-nav-item className="font-medium underline-offset-2 hover:underline">
                          {e.patient_name ?? m.common.unknown}
                        </Link>
                        <span className="block font-mono text-micro text-ink-3">
                          {[e.uhid, ageSex(e, m, t)].filter(Boolean).join(" · ")}
                        </span>
                      </TD>
                      <TD className="tabular whitespace-nowrap text-ink-2 max-sm:hidden">
                        {formatTime(e.checked_in_at, tag)}
                        <span className="block text-micro text-ink-3">{formatRelative(e.checked_in_at, tag)}</span>
                      </TD>
                      <TD>
                        <VisitStatusTag status={e.status} />
                      </TD>
                      <TD className="max-w-[22rem] truncate text-ink-2 max-lg:hidden">{e.complaint ?? ""}</TD>
                      <TD className="text-right">
                        <VisitActions
                          visitId={e.visit_id}
                          status={e.status}
                          moves={RECEPTION_MOVES}
                          primary={e.status === "waiting" ? "called" : e.status === "no_show" ? "waiting" : null}
                          label={e.token_label}
                        />
                      </TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            </div>
          ) : null}
          <p className="text-micro text-ink-3">
            {queue.dataUpdatedAt ? t(m.queue.updated, { time: formatTime(new Date(queue.dataUpdatedAt), tag) }) : null}
          </p>
        </>
      ) : null}
      {current ? <VisitDialog open={visitOpen} onOpenChange={setVisitOpen} context={current} /> : null}
      {current ? <ImportDialog open={importOpen} onOpenChange={setImportOpen} context={current} /> : null}
    </Page>
  );
}

/* ------------------------------------------------------------------ */
/* Doctor: my worklist                                                 */
/* ------------------------------------------------------------------ */

/**
 * `GET /visits/worklist` lists my visits plus unassigned ones in my
 * departments, but carries no patient names; those come from the
 * department queues (one call per department, not per patient).
 */
export function DoctorWorklist() {
  const { m, t, tag } = useI18n();
  const router = useRouter();
  const { user } = useSession();
  const worklist = useWorklist(TODAY);
  const visits = useMemo(() => worklist.data ?? [], [worklist.data]);
  const departments = useMemo(() => Array.from(new Set(visits.map((v) => v.department_id))), [visits]);
  const queues = useQueries({
    queries: departments.map((id) => ({
      queryKey: qk.queue(id, TODAY),
      queryFn: () => getDepartmentQueue(id),
      refetchInterval: 15_000,
    })),
  });
  const people = new Map<string, QueueItem>();
  for (const q of queues) for (const it of q.data?.items ?? []) people.set(it.visit_id, it);
  const [filter, setFilter] = useState<VisitStatus | "all">("all");
  const counts = useCounts(visits);
  const ref = useRef<HTMLDivElement>(null);

  const ordered = [...visits].sort((a, b) => a.token_number - b.token_number);
  const shown = filter === "all" ? ordered : ordered.filter((v) => v.status === filter);
  const next = ordered.find((v) => v.status === "called") ?? ordered.find((v) => v.status === "waiting");
  const inConsult = ordered.find((v) => v.status === "in_consult" && (v.assigned_doctor_id === null || v.assigned_doctor_id === user.id));
  const openSnapshot = (v: Visit) => router.push(`/doctor/patients/${v.patient_id}?visit=${v.id}`);

  useShortcuts({
    j: () => moveFocus(ref.current, 1),
    k: () => moveFocus(ref.current, -1),
  });

  return (
    <Page wide>
      <PageHeader
        meta={formatDate(new Date(), tag)}
        title={m.queue.worklist}
        description={m.worklist.intro}
        actions={
          next && !inConsult ? (
            <VisitActions
              visitId={next.id}
              status={next.status}
              moves={["in_consult"]}
              primary="in_consult"
              label={next.token_label}
              onMoved={openSnapshot}
            />
          ) : null
        }
      />
      {inConsult ? (
        <div className="flex flex-wrap items-center gap-3 rounded-card border border-primary/30 bg-primary-wash px-4 py-3">
          <span className="text-label text-ink-2">{m.worklist.inConsult}</span>
          <TokenLabel label={inConsult.token_label} />
          <span className="font-medium">{people.get(inConsult.id)?.patient_name ?? ""}</span>
          <span className="ml-auto flex gap-2">
            <ButtonLink href={`/doctor/patients/${inConsult.patient_id}?visit=${inConsult.id}`} size="sm" variant="primary">
              {m.queue.openSnapshot}
            </ButtonLink>
          </span>
        </div>
      ) : null}
      {worklist.error ? <QueryErrorState error={worklist.error} onRetry={() => void worklist.refetch()} /> : null}
      {worklist.isPending ? <SkeletonText lines={6} /> : null}
      {worklist.data ? (
        <>
          <StatusFilter counts={counts} total={visits.length} value={filter} onChange={setFilter} />
          {visits.length === 0 ? <EmptyState title={m.worklist.emptyTitle} body={m.worklist.empty} /> : null}
          {shown.length > 0 ? (
            <div ref={ref} className="overflow-x-auto rounded-card border border-line bg-surface">
              <Table caption={m.queue.worklist}>
                <THead>
                  <TR>
                    <TH>{m.queue.token}</TH>
                    <TH>{m.queue.patient}</TH>
                    <TH className="max-sm:hidden">{m.queue.arrived}</TH>
                    <TH>{m.queue.status}</TH>
                    <TH className="max-lg:hidden">{m.queue.reason}</TH>
                    <TH className="text-right">
                      <span className="sr-only">{m.queue.actions}</span>
                    </TH>
                  </TR>
                </THead>
                <TBody>
                  {shown.map((v) => {
                    const person = people.get(v.id);
                    return (
                      <TR key={v.id} className={cn(v.status === "done" || v.status === "cancelled" ? "text-ink-3" : undefined)}>
                        <TD className="whitespace-nowrap">
                          <TokenLabel label={v.token_label} />
                        </TD>
                        <TD className="min-w-[12rem]">
                          <Link href={`/doctor/patients/${v.patient_id}?visit=${v.id}`} data-nav-item className="font-medium underline-offset-2 hover:underline">
                            {person?.patient_name ?? m.worklist.patientLoading}
                          </Link>
                          {person ? (
                            <span className="block font-mono text-micro text-ink-3">{[person.uhid, ageSex(person, m, t)].filter(Boolean).join(" · ")}</span>
                          ) : null}
                        </TD>
                        <TD className="tabular whitespace-nowrap text-ink-2 max-sm:hidden">
                          {formatTime(v.checked_in_at, tag)}
                          <span className="block text-micro text-ink-3">{formatRelative(v.checked_in_at, tag)}</span>
                        </TD>
                        <TD>
                          <VisitStatusTag status={v.status} />
                          {v.assigned_doctor_id === null && v.status !== "done" ? (
                            <span className="ml-1.5 text-micro text-ink-3">{m.worklist.unassigned}</span>
                          ) : null}
                        </TD>
                        <TD className="max-w-[22rem] truncate text-ink-2 max-lg:hidden">{v.complaint ?? ""}</TD>
                        <TD className="text-right">
                          <VisitActions
                            visitId={v.id}
                            status={v.status}
                            moves={DOCTOR_MOVES}
                            primary={v.status === "in_consult" ? "done" : v.status === "no_show" ? null : "in_consult"}
                            label={v.token_label}
                            onMoved={(nv) => (nv.status === "in_consult" ? openSnapshot(nv) : undefined)}
                          />
                        </TD>
                      </TR>
                    );
                  })}
                </TBody>
              </Table>
            </div>
          ) : null}
        </>
      ) : null}
    </Page>
  );
}
