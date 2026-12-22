"use client";

import { Camera, FileUp, ListChecks, RotateCw, Ticket } from "lucide-react";
import Link from "next/link";
import { useRef, useState } from "react";
import { allergyState } from "@/components/clinical/allergies";
import { IdentityBar } from "@/components/clinical/IdentityBar";
import { DocStatus } from "@/components/clinical/Snapshot";
import { Button, ButtonLink } from "@/components/ui/Button";
import { Field } from "@/components/ui/Field";
import { Select } from "@/components/ui/Select";
import { SkeletonText } from "@/components/ui/Skeleton";
import { EmptyState, QueryErrorState } from "@/components/ui/States";
import { StatusTag } from "@/components/ui/StatusTag";
import { useToast } from "@/components/ui/Toast";
import { ApiError } from "@/lib/api/client";
import { DOCUMENT_TYPES, IN_FLIGHT_STATUSES, type DocumentRead, type DocumentType, type Patient } from "@/lib/api/types";
import { formatDateTime, formatNumber, formatRelative } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { usePendingFor } from "@/lib/offline/provider";
import {
  useDepartmentQueue,
  useDocuments,
  usePatient,
  usePatientItems,
  useProcessing,
  useReprocess,
  useUploadDocument,
} from "@/lib/queries";
import { useWorkContext } from "@/lib/work-context";
import { DataRightsPanel } from "./LogDataRequest";
import { TokenLabel, VisitDialog, VisitStatusTag } from "./Visits";

export const MAX_UPLOAD_BYTES = 25 * 1024 * 1024;
const ACCEPT = "image/jpeg,image/png,image/webp,image/heic,image/heif,application/pdf";

function formatSize(bytes: number, tag: string): string {
  return bytes >= 1024 * 1024
    ? `${formatNumber(bytes / 1024 / 1024, tag, { maximumFractionDigits: 1 })} MB`
    : `${formatNumber(Math.ceil(bytes / 1024), tag)} KB`;
}

export function PatientRecordScreen({ id }: { id: string }) {
  const patient = usePatient(id);
  if (patient.isPending) {
    return (
      <div className="mx-auto max-w-6xl p-6">
        <SkeletonText lines={4} />
      </div>
    );
  }
  if (patient.error) {
    return (
      <div className="mx-auto max-w-6xl p-6">
        <QueryErrorState error={patient.error} onRetry={() => void patient.refetch()} />
      </div>
    );
  }
  return <PatientRecord patient={patient.data} />;
}

function PatientRecord({ patient }: { patient: Patient }) {
  const { m } = useI18n();
  const documents = useDocuments(patient.id);
  const items = usePatientItems(patient.id, documents.data);
  const pending = usePendingFor(patient.id).documents;
  return (
    <>
      <IdentityBar patient={patient} allergies={items.data ? allergyState(items.data, undefined) : null} />
      <div className="mx-auto grid max-w-6xl gap-8 px-4 py-6 sm:px-6 lg:grid-cols-[22rem_minmax(0,1fr)]">
        <div className="flex flex-col gap-6 self-start">
          <TodayVisit patient={patient} />
          <UploadPanel patientId={patient.id} />
          <DataRightsPanel patient={patient} />
        </div>
        <section aria-labelledby="docs-h" className="flex min-w-0 flex-col gap-3">
          <h2 id="docs-h" className="text-h2">
            {m.documents.title}
          </h2>
          {pending.length > 0 ? (
            <ul className="flex flex-col gap-1">
              {pending.map((o) => (
                <li key={o.id} className="flex items-center gap-2 text-dense">
                  <StatusTag tone="offline">{m.sync.stateQueued}</StatusTag>
                  <span className="truncate">{o.label}</span>
                </li>
              ))}
            </ul>
          ) : null}
          {documents.isPending ? <SkeletonText lines={4} /> : null}
          {documents.error ? <QueryErrorState error={documents.error} onRetry={() => void documents.refetch()} /> : null}
          {documents.data?.length === 0 && pending.length === 0 ? <EmptyState title={m.documents.empty} /> : null}
          {documents.data && documents.data.length > 0 ? (
            <ul className="divide-y divide-line rounded-card border border-line bg-surface" data-testid="document-list">
              {documents.data.map((d) => (
                <DocumentRow
                  key={d.id}
                  doc={d}
                  unverified={(items.data ?? []).filter((i) => i.source_document_id === d.id && !i.verified && i.review_status !== "rejected").length}
                />
              ))}
            </ul>
          ) : null}
        </section>
      </div>
    </>
  );
}

/* ---- today's visit and token ---- */

function TodayVisit({ patient }: { patient: Patient }) {
  const { m } = useI18n();
  const { current } = useWorkContext();
  const queue = useDepartmentQueue(current?.department.id ?? null, "today");
  const [open, setOpen] = useState(false);
  if (!current) return null;
  const visit = queue.data?.items.find(
    (v) => v.patient_id === patient.id && (v.status === "waiting" || v.status === "called" || v.status === "in_consult"),
  );
  return (
    <section aria-labelledby="visit-h" className="flex flex-col gap-3 rounded-card border border-line bg-surface p-4">
      <h2 id="visit-h" className="text-h3">
        {m.visit.todayTitle}
      </h2>
      {visit ? (
        <div className="flex flex-wrap items-center gap-3">
          <TokenLabel label={visit.token_label} />
          <VisitStatusTag status={visit.status} />
          <span className="text-micro text-ink-3">{current.department.name}</span>
        </div>
      ) : (
        <>
          <p className="text-dense text-ink-2">{m.visit.noneToday}</p>
          <Button variant="primary" className="self-start" onClick={() => setOpen(true)}>
            <Ticket aria-hidden />
            {m.visit.issue}
          </Button>
        </>
      )}
      <VisitDialog open={open} onOpenChange={setOpen} context={current} patient={patient} />
    </section>
  );
}

/* ---- one document and its processing state ---- */

function DocumentRow({ doc, unverified }: { doc: DocumentRead; unverified: number }) {
  const { m, p, t, tag } = useI18n();
  const { notify } = useToast();
  const inFlight = IN_FLIGHT_STATUSES.includes(doc.status);
  const processing = useProcessing(doc.id, inFlight || doc.status === "failed");
  const reprocess = useReprocess(doc.patient_id);
  const attempts = processing.data?.attempts ?? 0;
  return (
    <li className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3" data-testid="document-row" data-status={doc.status}>
      <div className="min-w-0 flex-1">
        <p className="text-dense font-medium">{m.documents.types[doc.doc_type]}</p>
        <p className="truncate text-micro text-ink-3">
          <span className="tabular">{formatDateTime(doc.created_at, tag)}</span>
          {doc.filename ? (
            <>
              {" "}
              · <span lang="en">{doc.filename}</span>
            </>
          ) : null}
        </p>
        {inFlight ? (
          <p className="mt-0.5 text-micro text-ink-2" aria-live="polite">
            {processing.data?.processing_started_at
              ? t(m.processing.started, { time: formatRelative(processing.data.processing_started_at, tag) })
              : m.processing.queued}
            {attempts > 1 ? ` · ${t(m.processing.attempt, { n: attempts })}` : ""}
          </p>
        ) : null}
      </div>
      <DocStatus status={doc.status} />
      {doc.status === "extracted" ? (
        <ButtonLink href={`/reception/verify/${doc.id}`} size="sm" variant="primary">
          <ListChecks aria-hidden />
          {unverified > 0 ? p(unverified, m.documents.itemsToVerify) : m.documents.verifyNow}
        </ButtonLink>
      ) : null}
      {doc.status === "verified" ? (
        <Link href={`/reception/verify/${doc.id}`} className="text-label text-primary underline underline-offset-2">
          {m.common.open}
        </Link>
      ) : null}
      {doc.status === "failed" ? (
        <div className="flex w-full flex-wrap items-center gap-3">
          <p className="flex-1 text-micro text-warning">
            {t(m.processing.failed, {
              reason: processing.data?.error ?? m.processing.unknownError,
              n: attempts || 1,
            })}
          </p>
          <Button
            size="sm"
            busy={reprocess.isPending}
            onClick={() =>
              reprocess.mutate(
                { documentId: doc.id },
                {
                  onSuccess: () => notify(m.processing.requeued),
                  onError: (err) => notify(m.processing.requeueFailed, err instanceof ApiError ? err.code : undefined),
                },
              )
            }
          >
            <RotateCw aria-hidden />
            {m.processing.reprocess}
          </Button>
        </div>
      ) : null}
    </li>
  );
}

/* ---- upload ---- */

type UploadState = { name: string; size: number; loaded: number; total: number };

function UploadPanel({ patientId }: { patientId: string }) {
  const { m, t, p, tag } = useI18n();
  const upload = useUploadDocument(patientId);
  const { notify } = useToast();
  const [docType, setDocType] = useState<DocumentType | null>(null);
  const [typeError, setTypeError] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const [current, setCurrent] = useState<UploadState | null>(null);
  const [done, setDone] = useState<string[]>([]);
  const cameraRef = useRef<HTMLInputElement>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const pick = (ref: React.RefObject<HTMLInputElement | null>) => {
    if (!docType) {
      setTypeError(true);
      return;
    }
    ref.current?.click();
  };

  const onFiles = async (files: FileList | null) => {
    if (!files || !docType) return;
    const errs: string[] = [];
    const sent: string[] = [];
    for (const file of Array.from(files)) {
      if (!ACCEPT.split(",").includes(file.type)) {
        errs.push(t(m.documents.badType, { name: file.name }));
        continue;
      }
      if (file.size > MAX_UPLOAD_BYTES) {
        errs.push(t(m.documents.tooLarge, { name: file.name, limit: formatSize(MAX_UPLOAD_BYTES, tag) }));
        continue;
      }
      setCurrent({ name: file.name, size: file.size, loaded: 0, total: file.size });
      try {
        const res = await upload.mutateAsync({
          file,
          docType,
          onProgress: (loaded, total) => setCurrent({ name: file.name, size: file.size, loaded, total }),
        });
        if (res.queued) notify(m.sync.savedLocally, `${file.name} · ${formatSize(file.size, tag)}`);
        else sent.push(file.name);
      } catch (err) {
        const code = err instanceof ApiError ? err.code : "";
        errs.push(`${file.name}: ${(m.documents.uploadErrors as Record<string, string>)[code] ?? (err instanceof Error ? err.message : "?")}`);
      }
    }
    setCurrent(null);
    setProblems(errs);
    setDone(sent);
  };

  return (
    <section id="upload" aria-labelledby="upload-h" className="flex flex-col gap-4 rounded-card border border-line bg-surface p-4">
      <div>
        <h2 id="upload-h" className="text-h2">
          {m.documents.uploadTitle}
        </h2>
        <p className="mt-1 text-dense text-ink-2">{m.documents.dropHint}</p>
      </div>
      <Field label={m.documents.docType} error={typeError && !docType ? m.common.required : null} required>
        <Select<DocumentType>
          value={docType}
          onValueChange={(v) => {
            setDocType(v);
            setTypeError(false);
          }}
          placeholder={m.documents.docType}
          options={DOCUMENT_TYPES.map((d) => ({ value: d, label: m.documents.types[d] }))}
        />
      </Field>
      <div className="flex flex-wrap gap-2">
        <Button variant="primary" onClick={() => pick(cameraRef)} disabled={upload.isPending} className="pointer-fine:hidden">
          <Camera aria-hidden />
          {m.documents.takePhoto}
        </Button>
        <Button onClick={() => pick(fileRef)} disabled={upload.isPending}>
          <FileUp aria-hidden />
          {m.documents.chooseFile}
        </Button>
      </div>
      <input
        ref={cameraRef}
        type="file"
        accept="image/*"
        capture="environment"
        className="sr-only"
        tabIndex={-1}
        aria-hidden
        onChange={(e) => {
          void onFiles(e.target.files);
          e.target.value = "";
        }}
      />
      <input
        ref={fileRef}
        type="file"
        accept={ACCEPT}
        multiple
        className="sr-only"
        tabIndex={-1}
        aria-hidden
        data-testid="upload-input"
        onChange={(e) => {
          void onFiles(e.target.files);
          e.target.value = "";
        }}
      />
      {current ? (
        <div className="flex flex-col gap-1.5">
          <label htmlFor="upload-progress" className="flex justify-between gap-2 text-dense text-ink-2">
            <span className="truncate">{t(m.documents.uploading, { name: current.name })}</span>
            <span className="tabular shrink-0">
              {formatSize(current.loaded, tag)} / {formatSize(current.total, tag)}
            </span>
          </label>
          <progress id="upload-progress" max={current.total || 1} value={current.loaded} className="dm-progress w-full" />
        </div>
      ) : null}
      {done.length > 0 && !current ? (
        <p role="status" className="text-dense text-ink-2">
          {p(done.length, m.documents.sentForReading)}
        </p>
      ) : null}
      {problems.length > 0 ? (
        <ul role="alert" className="flex flex-col gap-1 rounded-control border border-warning/40 bg-warning-surface px-3 py-2 text-dense">
          {problems.map((pr) => (
            <li key={pr}>{pr}</li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
