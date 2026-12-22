"use client";

import { Check, CheckCheck, Pencil, ShieldAlert, Split, Undo2, X } from "lucide-react";
import Link from "next/link";
import { useMemo, useRef, useState } from "react";
import { DocumentFile } from "@/components/clinical/DocumentFile";
import { matchLines } from "@/components/clinical/SourceViewer";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Dialog } from "@/components/ui/Dialog";
import { Field, Input, Textarea } from "@/components/ui/Field";
import { Kbd } from "@/components/ui/Kbd";
import { Segmented } from "@/components/ui/Segmented";
import { SkeletonText } from "@/components/ui/Skeleton";
import { QueryErrorState } from "@/components/ui/States";
import { StatusTag } from "@/components/ui/StatusTag";
import { useToast } from "@/components/ui/Toast";
import { ApiError } from "@/lib/api/client";
import type { RejectReason } from "@/lib/api/documents";
import type { ClinicalItem, ClinicalKind, DocumentDetail } from "@/lib/api/types";
import { bulkConfirmable, confidenceBand, isHighAlertMedication, readersDisagree } from "@/lib/clinical/verification";
import { formatDate } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { useCorrectItem, useDocument, useRejectItem, useResetItem, useVerifyItems, type ItemCorrection } from "@/lib/queries";
import { moveFocus, useShortcuts } from "@/lib/shortcuts";
import { cn } from "@/lib/utils";
import { Page, PageHeader } from "./PageHeader";

type Decision = "confirmed" | "edited" | "rejected" | "queued";
const KIND_ORDER: ClinicalKind[] = ["allergy", "medication", "observation", "condition", "procedure"];

/** The server's review state is the source of truth for what is decided. */
function serverDecision(item: ClinicalItem): Decision | undefined {
  switch (item.review_status) {
    case "verified":
      return "confirmed";
    case "edited":
      return "edited";
    case "rejected":
      return "rejected";
    default:
      return item.verified ? "confirmed" : undefined;
  }
}

export function VerifyScreen({ documentId }: { documentId: string }) {
  const doc = useDocument(documentId);
  if (doc.isPending) {
    return (
      <Page wide>
        <SkeletonText lines={6} />
      </Page>
    );
  }
  if (doc.error) {
    return (
      <Page wide>
        <QueryErrorState error={doc.error} onRetry={() => void doc.refetch()} />
      </Page>
    );
  }
  return <VerifyView doc={doc.data} />;
}

function VerifyView({ doc }: { doc: DocumentDetail }) {
  const { m, p, t, tag } = useI18n();
  const { notify } = useToast();
  const verify = useVerifyItems(doc, `${m.documents.types[doc.doc_type]} · ${formatDate(doc.created_at, tag)}`);
  const correct = useCorrectItem(doc.id, doc.patient_id);
  const reject = useRejectItem(doc.id, doc.patient_id);
  const reset = useResetItem(doc.id, doc.patient_id);
  // Decisions made on this device that the server has not echoed yet
  // (offline queue). Everything else is read from review_status.
  const [queued, setQueued] = useState<Set<string>>(new Set());
  const [active, setActive] = useState<string | null>(null);
  const [acks, setAcks] = useState<Set<string>>(new Set());
  const [editing, setEditing] = useState<ClinicalItem | null>(null);
  const [rejecting, setRejecting] = useState<ClinicalItem | null>(null);
  const listRef = useRef<HTMLDivElement>(null);

  const items = useMemo(
    () => [...doc.items].sort((a, b) => KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind)),
    [doc.items],
  );
  const decisionOf = (i: ClinicalItem): Decision | undefined => serverDecision(i) ?? (queued.has(i.id) ? "queued" : undefined);
  const bulk = bulkConfirmable(items, queued);
  const reviewed = items.filter((i) => decisionOf(i) !== undefined).length;
  const counts = { confirmed: 0, edited: 0, rejected: 0 };
  for (const i of items) {
    const d = serverDecision(i);
    if (d === "confirmed" || d === "edited" || d === "rejected") counts[d] += 1;
  }
  const notReady = doc.status !== "extracted" && doc.status !== "verified";

  useShortcuts({ j: () => moveFocus(listRef.current, 1), k: () => moveFocus(listRef.current, -1) });

  const fail = (err: unknown) => {
    const code = err instanceof ApiError ? err.code : "";
    notify((m.verify.errors as Record<string, string>)[code] ?? m.verify.errors.generic, err instanceof ApiError ? `${err.status} ${err.code}` : undefined);
  };

  const confirm = async (ids: string[]) => {
    try {
      const res = await verify.mutateAsync(ids);
      if (res.queued) {
        setQueued((s) => new Set([...s, ...ids]));
        notify(m.sync.savedLocally);
      }
    } catch (err) {
      fail(err);
    }
  };

  const activeItem = items.find((i) => i.id === active) ?? null;

  return (
    <Page wide>
      <PageHeader
        meta={
          <Link href={`/reception/patients/${doc.patient_id}`} className="underline underline-offset-2">
            {m.verify.backToRecord}
          </Link>
        }
        title={m.verify.title}
        description={`${m.documents.types[doc.doc_type]} · ${formatDate(doc.created_at, tag)}${doc.filename ? ` · ${doc.filename}` : ""}`}
        actions={
          <span className="tabular text-dense text-ink-2" aria-live="polite">
            {t(m.verify.progress, { done: reviewed, total: items.length })}
          </span>
        }
      />
      <p className="max-w-prose text-dense text-ink-2">{m.verify.intro}</p>
      {notReady ? (
        <p className="rounded-card border border-line bg-sunken px-4 py-3 text-dense text-ink-2">{m.verify.notReady}</p>
      ) : null}
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <SourcePane doc={doc} activeItem={activeItem} />
        <div className="flex min-w-0 flex-col gap-4">
          {items.length === 0 ? <p className="text-dense text-ink-3">{m.verify.noItems}</p> : null}
          {bulk.length > 0 && !notReady ? (
            <div className="flex flex-col gap-1 rounded-card border border-line bg-surface p-3">
              <Button variant="primary" onClick={() => void confirm(bulk.map((i) => i.id))} busy={verify.isPending} className="self-start">
                <CheckCheck aria-hidden />
                {t(m.verify.confirmHigh, { count: bulk.length })}
              </Button>
              <p className="text-micro text-ink-3">{m.verify.confirmHighHint}</p>
            </div>
          ) : null}
          <div ref={listRef} className="flex flex-col gap-5">
            {KIND_ORDER.map((kind) => {
              const group = items.filter((i) => i.kind === kind);
              if (group.length === 0) return null;
              return (
                <section key={kind} aria-labelledby={`g-${kind}`} className="flex flex-col gap-2">
                  <h2 id={`g-${kind}`} className="text-h3">
                    {m.verify.groups[kind]} <span className="font-normal text-ink-3">({group.length})</span>
                  </h2>
                  <ul className="flex flex-col divide-y divide-line rounded-card border border-line bg-surface">
                    {group.map((item) => (
                      <ItemRow
                        key={item.id}
                        item={item}
                        decision={decisionOf(item)}
                        acked={acks.has(item.id)}
                        disabled={notReady}
                        onAck={(v) =>
                          setAcks((s) => {
                            const n = new Set(s);
                            if (v) n.add(item.id);
                            else n.delete(item.id);
                            return n;
                          })
                        }
                        onFocus={() => setActive(item.id)}
                        onConfirm={() => void confirm([item.id])}
                        onEdit={() => setEditing(item)}
                        onReject={() => setRejecting(item)}
                        onUndo={() => reset.mutate(item.id, { onError: fail })}
                        busy={verify.isPending || reset.isPending}
                      />
                    ))}
                  </ul>
                </section>
              );
            })}
          </div>
          {items.length > 0 && reviewed === items.length ? (
            <p role="status" className="rounded-card border border-normal/30 bg-normal-surface px-4 py-3 text-dense">
              {m.verify.allDone} {t(m.verify.summary, counts)}
            </p>
          ) : null}
          <p className="text-micro text-ink-3 max-sm:hidden">{m.verify.keyboardHint}</p>
        </div>
      </div>

      <EditDialog
        item={editing}
        onClose={() => setEditing(null)}
        busy={correct.isPending}
        onSave={async (body) => {
          if (!editing) return;
          try {
            await correct.mutateAsync({ itemId: editing.id, body });
            setEditing(null);
          } catch (err) {
            fail(err);
          }
        }}
      />
      <RejectDialog
        item={rejecting}
        onClose={() => setRejecting(null)}
        busy={reject.isPending}
        onReject={async (reason, note) => {
          if (!rejecting) return;
          try {
            await reject.mutateAsync({ itemId: rejecting.id, reason, note });
            setRejecting(null);
          } catch (err) {
            fail(err);
          }
        }}
      />
      <span className="sr-only">{p(items.length - reviewed, m.documents.itemsToVerify)}</span>
    </Page>
  );
}

/* ------------------------------------------------------------------ */

function ItemRow({
  item,
  decision,
  acked,
  disabled,
  onAck,
  onFocus,
  onConfirm,
  onEdit,
  onReject,
  onUndo,
  busy,
}: {
  item: ClinicalItem;
  decision: Decision | undefined;
  acked: boolean;
  disabled: boolean;
  onAck: (v: boolean) => void;
  onFocus: () => void;
  onConfirm: () => void;
  onEdit: () => void;
  onReject: () => void;
  onUndo: () => void;
  busy: boolean;
}) {
  const { m, t, tag } = useI18n();
  const band = confidenceBand(item.confidence);
  const highAlert = isHighAlertMedication(item);
  const disagree = readersDisagree(item);
  const alternatives = (item.data?.ocr?.alternatives ?? []).filter((a) => a && a !== item.value);
  const needsAck = highAlert || disagree;
  const blocked = needsAck && !acked;
  const done = decision !== undefined;
  const range = item.data?.reference_range;
  const original = item.original_values as { label?: string; value?: string; unit?: string } | null | undefined;

  const onKeyDown = (e: React.KeyboardEvent<HTMLLIElement>) => {
    if (e.target !== e.currentTarget || done || disabled) return;
    const k = e.key.toLowerCase();
    if (k === "enter" && !blocked) onConfirm();
    else if (k === "e") onEdit();
    else if (k === "x") onReject();
    else return;
    e.preventDefault();
  };

  return (
    <li
      data-nav-item
      data-testid="verify-item"
      data-decision={decision ?? "pending"}
      tabIndex={0}
      onFocus={onFocus}
      onMouseEnter={onFocus}
      onKeyDown={onKeyDown}
      aria-label={`${item.label} ${item.value ?? ""} ${item.unit ?? ""}`}
      className={cn(
        "flex flex-col gap-2 px-4 py-3 outline-offset-[-2px] focus:bg-primary-wash/40",
        needsAck && !done && "[box-shadow:inset_3px_0_0_var(--warning)]",
      )}
    >
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className={cn("text-body font-medium", decision === "rejected" && "text-ink-3 line-through")} lang="en">
          {item.label}
        </span>
        {item.value ? (
          <span className={cn("font-mono text-data", !done && "pencil", decision === "rejected" && "text-ink-3 line-through")}>
            {item.value}
            {item.unit ? <span className="ml-1 text-ink-3">{item.unit}</span> : null}
          </span>
        ) : null}
        {item.date ? <span className="tabular text-micro text-ink-3">{formatDate(item.date, tag)}</span> : null}
        <span className="ml-auto flex items-center gap-1.5">
          <StatusTag size="sm" tone={band === "high" ? "neutral" : band === "check" ? "pencil" : "warning"} icon={band === "high" ? "none" : undefined}>
            {m.verify.confidenceLabel}: {m.verify.confidence[band]}
          </StatusTag>
        </span>
      </div>
      {range && (range.low !== null || range.high !== null || range.text) ? (
        <p className="text-micro text-ink-3">
          {m.labs.refShort}: {range.text ?? [range.low, range.high].map((x) => x ?? "").join("–")}
          {range.source === "typical" ? ` · ${m.labs.refTypical}` : ` · ${m.labs.refReport}`}
        </p>
      ) : null}
      {decision === "edited" && original ? (
        <p className="text-micro text-ink-3">
          {t(m.verify.originalWas, {
            value: [original.label, original.value, original.unit].filter(Boolean).join(" "),
          })}
        </p>
      ) : null}
      {decision === "rejected" && item.review_reason ? (
        <p className="text-micro text-ink-3">{t(m.verify.rejectedBecause, { reason: item.review_reason })}</p>
      ) : null}
      {disagree && !done ? (
        <div className="flex flex-col gap-1.5 rounded-control border border-warning/40 bg-warning-surface px-3 py-2" data-testid="ocr-disagree">
          <p className="flex items-center gap-1.5 text-label font-semibold text-warning">
            <Split aria-hidden className="size-4" />
            {m.verify.disagreeTitle}
          </p>
          <p className="text-micro text-ink-2">{m.verify.disagreeHint}</p>
          {alternatives.length > 0 ? (
            <p className="text-micro text-ink-2">
              {m.verify.alternatives}:{" "}
              {alternatives.map((a, i) => (
                <span key={a}>
                  {i > 0 ? ", " : null}
                  <span className="font-mono text-ink">{a}</span>
                </span>
              ))}
            </p>
          ) : null}
        </div>
      ) : null}
      {highAlert && !done ? (
        <div className="flex flex-col gap-1.5 rounded-control border border-warning/40 bg-warning-surface px-3 py-2" data-testid="high-alert">
          <p className="flex items-center gap-1.5 text-label font-semibold text-warning">
            <ShieldAlert aria-hidden className="size-4" />
            {m.verify.highAlert}
            {item.data?.formulary?.name ? <span className="font-normal text-ink-2">({item.data.formulary.name})</span> : null}
          </p>
          <p className="text-micro text-ink-2">{m.verify.highAlertHint}</p>
        </div>
      ) : null}
      {needsAck && !done ? (
        <Checkbox checked={acked} onCheckedChange={onAck}>
          {highAlert ? m.verify.highAlertAck : m.verify.disagreeAck}
        </Checkbox>
      ) : null}
      {done ? (
        <div className="flex flex-wrap items-center gap-2">
          <StatusTag
            tone={decision === "rejected" ? "neutral" : decision === "queued" ? "offline" : "normal"}
            icon={decision === "rejected" ? "rejected" : undefined}
          >
            {decision === "rejected"
              ? m.verify.rejected
              : decision === "queued"
                ? m.sync.stateQueued
                : decision === "edited"
                  ? m.verify.corrected
                  : m.verify.confirmed}
          </StatusTag>
          {decision !== "queued" ? (
            <Button size="sm" variant="quiet" onClick={onUndo} disabled={busy} aria-label={`${m.verify.undo} ${item.label}`}>
              <Undo2 aria-hidden />
              {m.verify.undo}
            </Button>
          ) : null}
        </div>
      ) : (
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="primary" onClick={onConfirm} disabled={blocked || disabled} busy={busy}>
            <Check aria-hidden />
            {m.verify.confirm}
            <Kbd className="ml-1 border-white/30 bg-transparent text-on-primary max-sm:hidden">↵</Kbd>
          </Button>
          <Button size="sm" onClick={onEdit} disabled={disabled}>
            <Pencil aria-hidden />
            {m.verify.edit}
          </Button>
          <Button size="sm" variant="quiet" onClick={onReject} disabled={disabled}>
            <X aria-hidden />
            {m.verify.reject}
          </Button>
        </div>
      )}
    </li>
  );
}

/* ------------------------------------------------------------------ */

function SourcePane({ doc, activeItem }: { doc: DocumentDetail; activeItem: ClinicalItem | null }) {
  const { m } = useI18n();
  const text = doc.extracted_text ?? "";
  const hits = useMemo(
    () => matchLines(text, activeItem ? `${activeItem.label} ${activeItem.value ?? ""}` : undefined),
    [text, activeItem],
  );
  const cite = activeItem?.data?.citation ?? null;
  return (
    <section
      aria-labelledby="src-h"
      className="flex min-w-0 flex-col gap-3 self-start lg:sticky lg:top-[calc(var(--spacing-header)+0.75rem)]"
    >
      <h2 id="src-h" className="text-h3">
        {m.verify.source}
      </h2>
      <DocumentFile documentId={doc.id} page={cite?.page ?? null} bbox={cite?.bbox ?? null} label={activeItem?.label ?? m.verify.source} />
      {cite?.quote ? (
        <p className="text-micro text-ink-2">
          {m.citation.quote}: <q className="font-mono text-ink">{cite.quote}</q>
        </p>
      ) : null}
      {text ? (
        <details className="flex flex-col gap-1.5" open={!activeItem?.data?.citation}>
          <summary className="cursor-pointer text-label text-ink-2">{m.verify.extractedText}</summary>
          <pre className="mt-1.5 max-h-[50vh] overflow-auto rounded-card border border-line bg-sunken p-3 font-mono text-[0.8125rem] leading-relaxed whitespace-pre-wrap">
            {text.split("\n").map((line, i) =>
              hits.has(i) ? (
                <mark key={i} className="rounded-[2px] bg-warning-fill/45 text-ink outline outline-1 outline-warning">
                  {line}
                  {"\n"}
                </mark>
              ) : (
                <span key={i}>
                  {line}
                  {"\n"}
                </span>
              ),
            )}
          </pre>
        </details>
      ) : null}
    </section>
  );
}

/* ------------------------------------------------------------------ */

function EditDialog({
  item,
  onClose,
  onSave,
  busy,
}: {
  item: ClinicalItem | null;
  onClose: () => void;
  onSave: (body: ItemCorrection) => void;
  busy: boolean;
}) {
  const { m } = useI18n();
  return (
    <Dialog open={item !== null} onOpenChange={(o) => !o && onClose()} title={m.verify.editTitle} size="sm">
      {item ? <EditForm key={item.id} item={item} onCancel={onClose} onSave={onSave} busy={busy} /> : null}
    </Dialog>
  );
}

function EditForm({
  item,
  onCancel,
  onSave,
  busy,
}: {
  item: ClinicalItem;
  onCancel: () => void;
  onSave: (body: ItemCorrection) => void;
  busy: boolean;
}) {
  const { m } = useI18n();
  const [label, setLabel] = useState(item.label);
  const [value, setValue] = useState(item.value ?? "");
  const [unit, setUnit] = useState(item.unit ?? "");
  const [date, setDate] = useState(item.date ?? "");
  const [reason, setReason] = useState("");
  const [tried, setTried] = useState(false);
  const labelErr = tried && !label.trim() ? m.common.required : null;
  const reasonErr = tried && reason.trim().length < 3 ? m.verify.reasonTooShort : null;
  return (
    <form
      className="flex flex-col gap-4"
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        setTried(true);
        if (!label.trim() || reason.trim().length < 3) return;
        onSave({
          label: label.trim(),
          value: value.trim() || null,
          unit: unit.trim() || null,
          effective_date: date || null,
          reason: reason.trim(),
        });
      }}
    >
      <Field label={m.verify.label} error={labelErr} required>
        <Input value={label} onChange={(e) => setLabel(e.target.value)} lang="en" maxLength={512} />
      </Field>
      <div className="grid grid-cols-[2fr_1fr] gap-3">
        <Field label={m.verify.value}>
          <Input value={value} onChange={(e) => setValue(e.target.value)} className="font-mono" maxLength={512} />
        </Field>
        <Field label={m.verify.unit}>
          <Input value={unit} onChange={(e) => setUnit(e.target.value)} className="font-mono" lang="en" maxLength={64} />
        </Field>
      </div>
      <Field label={m.verify.date}>
        <Input type="date" value={date} onChange={(e) => setDate(e.target.value)} className="max-w-48" />
      </Field>
      <Field label={m.verify.editReason} hint={m.verify.editReasonHint} error={reasonErr} required>
        <Input value={reason} onChange={(e) => setReason(e.target.value)} maxLength={1000} />
      </Field>
      <div className="flex justify-end gap-2">
        <Button onClick={onCancel}>{m.common.cancel}</Button>
        <Button type="submit" variant="primary" busy={busy}>
          {m.common.save}
        </Button>
      </div>
    </form>
  );
}

function RejectDialog({
  item,
  onClose,
  onReject,
  busy,
}: {
  item: ClinicalItem | null;
  onClose: () => void;
  onReject: (reason: RejectReason, note?: string) => void;
  busy: boolean;
}) {
  const { m } = useI18n();
  return (
    <Dialog
      open={item !== null}
      onOpenChange={(o) => !o && onClose()}
      title={m.verify.rejectTitle}
      description={item ? `${item.label} ${item.value ?? ""} ${item.unit ?? ""}` : undefined}
      size="sm"
    >
      {item ? <RejectForm key={item.id} onCancel={onClose} onReject={onReject} busy={busy} /> : null}
    </Dialog>
  );
}

function RejectForm({
  onCancel,
  onReject,
  busy,
}: {
  onCancel: () => void;
  onReject: (reason: RejectReason, note?: string) => void;
  busy: boolean;
}) {
  const { m } = useI18n();
  const [reason, setReason] = useState<RejectReason | null>(null);
  const [note, setNote] = useState("");
  const [tried, setTried] = useState(false);
  const reasons: RejectReason[] = ["not_on_document", "misread", "duplicate", "other"];
  const noteRequired = reason === "other";
  const error = tried && !reason ? m.common.required : null;
  const noteError = tried && noteRequired && !note.trim() ? m.common.required : null;
  return (
    <form
      className="flex flex-col gap-4"
      noValidate
      onSubmit={(e) => {
        e.preventDefault();
        setTried(true);
        if (!reason || (noteRequired && !note.trim())) return;
        onReject(reason, note.trim() || undefined);
      }}
    >
      <Field label={m.verify.rejectReason} error={error} required>
        <div className="flex flex-col gap-1">
          <Segmented<RejectReason>
            value={reason}
            onValueChange={setReason}
            options={reasons.map((r) => ({ value: r, label: m.verify.rejectReasons[r] }))}
            vertical
          />
        </div>
      </Field>
      <Field label={m.verify.rejectNote} error={noteError} required={noteRequired}>
        <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} maxLength={900} />
      </Field>
      <div className="flex justify-end gap-2">
        <Button onClick={onCancel}>{m.common.cancel}</Button>
        <Button type="submit" variant="danger" busy={busy}>
          {m.verify.reject}
        </Button>
      </div>
    </form>
  );
}
