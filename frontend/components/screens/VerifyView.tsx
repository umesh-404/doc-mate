"use client";

import { useQuery } from "@tanstack/react-query";
import { Check, CheckCheck, Pencil, ShieldAlert, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { matchLines } from "@/components/clinical/SourceViewer";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Dialog } from "@/components/ui/Dialog";
import { Field, Input, Textarea } from "@/components/ui/Field";
import { Kbd } from "@/components/ui/Kbd";
import { Segmented } from "@/components/ui/Segmented";
import { Skeleton, SkeletonText } from "@/components/ui/Skeleton";
import { QueryErrorState } from "@/components/ui/States";
import { StatusTag } from "@/components/ui/StatusTag";
import { useToast } from "@/components/ui/Toast";
import { ApiError } from "@/lib/api/client";
import { getDocumentFile, type RejectReason } from "@/lib/api/documents";
import type { ClinicalItem, ClinicalKind, DocumentDetail } from "@/lib/api/types";
import { bulkConfirmable, confidenceBand, isHighAlertMedication } from "@/lib/clinical/verification";
import { formatDate, formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { useCorrectItem, useDocument, useRejectItem, useVerifyItems } from "@/lib/queries";
import { moveFocus, useShortcuts } from "@/lib/shortcuts";
import { cn } from "@/lib/utils";
import { Page, PageHeader } from "./PageHeader";

type Decision = "confirmed" | "edited" | "rejected" | "queued";
const KIND_ORDER: ClinicalKind[] = ["allergy", "medication", "observation", "condition", "procedure"];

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
  const correct = useCorrectItem(doc.id);
  const reject = useRejectItem(doc.id);
  const [decided, setDecided] = useState<Map<string, Decision>>(new Map());
  const [active, setActive] = useState<string | null>(null);
  const [acks, setAcks] = useState<Set<string>>(new Set());
  const [editing, setEditing] = useState<ClinicalItem | null>(null);
  const [rejecting, setRejecting] = useState<ClinicalItem | null>(null);
  const [featureMissing, setFeatureMissing] = useState(false);
  const listRef = useRef<HTMLDivElement>(null);

  const items = useMemo(
    () => [...doc.items].sort((a, b) => KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind)),
    [doc.items],
  );
  const decidedSet = useMemo(() => new Set(decided.keys()), [decided]);
  const bulk = bulkConfirmable(items, decidedSet);
  const reviewed = items.filter((i) => i.verified || decided.has(i.id)).length;
  const counts = { confirmed: 0, edited: 0, rejected: 0 };
  for (const [, d] of decided) if (d !== "queued") counts[d] += 1;
  counts.confirmed += items.filter((i) => i.verified && !decided.has(i.id)).length;

  useShortcuts({ j: () => moveFocus(listRef.current, 1), k: () => moveFocus(listRef.current, -1) });

  const mark = (ids: string[], d: Decision) =>
    setDecided((prev) => {
      const next = new Map(prev);
      for (const id of ids) next.set(id, d);
      return next;
    });

  const confirm = async (ids: string[]) => {
    try {
      const res = await verify.mutateAsync(ids);
      mark(ids, res.queued ? "queued" : "confirmed");
      if (res.queued) notify(m.sync.savedLocally);
    } catch (err) {
      notify(m.states.loadErrorTitle, err instanceof Error ? err.message : undefined);
    }
  };

  const handleMissing = (err: unknown) => {
    if (err instanceof ApiError && (err.isMissingEndpoint || err.status === 405)) {
      setFeatureMissing(true);
      return true;
    }
    return false;
  };

  const activeItem = items.find((i) => i.id === active) ?? null;

  return (
    <Page wide>
      <PageHeader
        meta={
          <Link href={`/reception/patients/${doc.patient_id}`} className="underline underline-offset-2">
            {m.common.back}
          </Link>
        }
        title={m.verify.title}
        description={m.verify.intro}
        actions={
          <span className="tabular text-dense text-ink-2" aria-live="polite">
            {t(m.verify.progress, { done: reviewed, total: items.length })}
          </span>
        }
      />
      {featureMissing ? (
        <p className="rounded-card border border-dashed border-control bg-surface px-4 py-3 text-dense text-ink-2">
          {m.verify.pendingFeature}
        </p>
      ) : null}
      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(0,1fr)]">
        <SourcePane doc={doc} activeItem={activeItem} />
        <div className="flex min-w-0 flex-col gap-4">
          {items.length === 0 ? <p className="text-dense text-ink-3">{m.verify.noItems}</p> : null}
          {bulk.length > 0 ? (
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
                        decision={item.verified && !decided.has(item.id) ? "confirmed" : decided.get(item.id)}
                        acked={acks.has(item.id)}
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
                        busy={verify.isPending}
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
            mark([editing.id], "edited");
            setEditing(null);
          } catch (err) {
            if (handleMissing(err)) setEditing(null);
            else notify(m.states.loadErrorTitle, err instanceof Error ? err.message : undefined);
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
            mark([rejecting.id], "rejected");
            setRejecting(null);
          } catch (err) {
            if (handleMissing(err)) setRejecting(null);
            else notify(m.states.loadErrorTitle, err instanceof Error ? err.message : undefined);
          }
        }}
      />
      <span className="sr-only">{p(items.length - reviewed, m.documents.itemsToVerify)}</span>
      <span hidden>{formatDateTime(doc.created_at, tag)}</span>
    </Page>
  );
}

/* ------------------------------------------------------------------ */

function ItemRow({
  item,
  decision,
  acked,
  onAck,
  onFocus,
  onConfirm,
  onEdit,
  onReject,
  busy,
}: {
  item: ClinicalItem;
  decision: Decision | undefined;
  acked: boolean;
  onAck: (v: boolean) => void;
  onFocus: () => void;
  onConfirm: () => void;
  onEdit: () => void;
  onReject: () => void;
  busy: boolean;
}) {
  const { m, tag } = useI18n();
  const band = confidenceBand(item.confidence);
  const highAlert = isHighAlertMedication(item);
  const blocked = highAlert && !acked;
  const done = decision !== undefined;

  const onKeyDown = (e: React.KeyboardEvent<HTMLLIElement>) => {
    if (e.target !== e.currentTarget || done) return;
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
      tabIndex={0}
      onFocus={onFocus}
      onMouseEnter={onFocus}
      onKeyDown={onKeyDown}
      aria-label={`${item.label} ${item.value ?? ""} ${item.unit ?? ""}`}
      className={cn(
        "flex flex-col gap-2 px-4 py-3 outline-offset-[-2px] focus:bg-primary-wash/40",
        highAlert && !done && "[box-shadow:inset_3px_0_0_var(--warning)]",
      )}
    >
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
        <span className="text-body font-medium" lang="en">
          {item.label}
        </span>
        {item.value ? (
          <span className={cn("font-mono text-data", !done && "pencil")}>
            {item.value}
            {item.unit ? <span className="ml-1 text-ink-3">{item.unit}</span> : null}
          </span>
        ) : null}
        {item.date ? <span className="tabular text-micro text-ink-3">{formatDate(item.date, tag)}</span> : null}
        <span className="ml-auto flex items-center gap-1.5">
          <span className="sr-only">{m.verify.confidenceLabel}:</span>
          <StatusTag size="sm" tone={band === "high" ? "neutral" : band === "check" ? "pencil" : "warning"} icon={band === "high" ? "none" : undefined}>
            {m.verify.confidence[band]}
          </StatusTag>
        </span>
      </div>
      {highAlert && !done ? (
        <div className="flex flex-col gap-1.5 rounded-control border border-warning/40 bg-warning-surface px-3 py-2">
          <p className="flex items-center gap-1.5 text-label font-semibold text-warning">
            <ShieldAlert aria-hidden className="size-4" />
            {m.verify.highAlert}
          </p>
          <p className="text-micro text-ink-2">{m.verify.highAlertHint}</p>
          <Checkbox checked={acked} onCheckedChange={onAck}>
            {m.verify.highAlertAck}
          </Checkbox>
        </div>
      ) : null}
      {done ? (
        <StatusTag
          tone={decision === "rejected" ? "neutral" : decision === "queued" ? "offline" : "normal"}
          icon={decision === "rejected" ? "rejected" : undefined}
          className="self-start"
        >
          {decision === "rejected"
            ? m.verify.rejected
            : decision === "queued"
              ? m.sync.stateQueued
              : decision === "edited"
                ? m.verify.edit
                : m.verify.confirmed}
        </StatusTag>
      ) : (
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="primary" onClick={onConfirm} disabled={blocked} busy={busy}>
            <Check aria-hidden />
            {m.verify.confirm}
            <Kbd className="ml-1 border-white/30 bg-transparent text-on-primary max-sm:hidden">↵</Kbd>
          </Button>
          <Button size="sm" onClick={onEdit}>
            <Pencil aria-hidden />
            {m.verify.edit}
          </Button>
          <Button size="sm" variant="quiet" onClick={onReject}>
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
  const file = useQuery({
    queryKey: ["document-file", doc.id],
    queryFn: ({ signal }) => getDocumentFile(doc.id, signal),
    retry: false,
    staleTime: 5 * 60_000,
  });
  const url = useMemo(() => (file.data ? URL.createObjectURL(file.data.blob) : null), [file.data]);
  useEffect(() => () => {
    if (url) URL.revokeObjectURL(url);
  }, [url]);
  const text = doc.extracted_text ?? "";
  const hits = useMemo(
    () => matchLines(text, activeItem ? `${activeItem.label} ${activeItem.value ?? ""}` : undefined),
    [text, activeItem],
  );
  return (
    <section
      aria-labelledby="src-h"
      className="flex min-w-0 flex-col gap-3 self-start lg:sticky lg:top-[calc(var(--spacing-header)+0.75rem)]"
    >
      <h2 id="src-h" className="text-h3">
        {m.verify.source}
      </h2>
      {file.isPending ? <Skeleton className="aspect-[3/4] w-full max-w-xl" /> : null}
      {url && file.data ? (
        file.data.contentType.includes("pdf") ? (
          <object data={url} type="application/pdf" className="h-[70vh] w-full rounded-card border border-line" aria-label={m.verify.source} />
        ) : (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={url} alt={m.verify.source} className="max-h-[70vh] w-full rounded-card border border-line bg-sunken object-contain" />
        )
      ) : null}
      {file.error ? <p className="text-dense text-ink-2">{m.verify.sourceUnavailable}</p> : null}
      {text ? (
        <div className="flex flex-col gap-1.5">
          <h3 className="text-label text-ink-2">{m.verify.extractedText}</h3>
          <pre className="max-h-[50vh] overflow-auto rounded-card border border-line bg-sunken p-3 font-mono text-[0.8125rem] leading-relaxed whitespace-pre-wrap">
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
        </div>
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
  onSave: (body: { label: string; value: string; unit: string; date?: string }) => void;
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
  onSave: (body: { label: string; value: string; unit: string; date?: string }) => void;
  busy: boolean;
}) {
  const { m } = useI18n();
  const [label, setLabel] = useState(item.label);
  const [value, setValue] = useState(item.value ?? "");
  const [unit, setUnit] = useState(item.unit ?? "");
  const [date, setDate] = useState(item.date ?? "");
  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault();
        onSave({ label, value, unit, date: date || undefined });
      }}
    >
      <Field label={m.verify.label}>
        <Input value={label} onChange={(e) => setLabel(e.target.value)} lang="en" />
      </Field>
      <div className="grid grid-cols-[2fr_1fr] gap-3">
        <Field label={m.verify.value}>
          <Input value={value} onChange={(e) => setValue(e.target.value)} className="font-mono" />
        </Field>
        <Field label={m.verify.unit}>
          <Input value={unit} onChange={(e) => setUnit(e.target.value)} className="font-mono" lang="en" />
        </Field>
      </div>
      <Field label={m.verify.date}>
        <Input type="date" value={date} onChange={(e) => setDate(e.target.value)} className="max-w-48" />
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
        <Textarea value={note} onChange={(e) => setNote(e.target.value)} rows={2} />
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
