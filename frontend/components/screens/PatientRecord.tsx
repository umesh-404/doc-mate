"use client";

import { Camera, FileUp, ListChecks } from "lucide-react";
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
import { DOCUMENT_TYPES, type DocumentType, type Patient } from "@/lib/api/types";
import { formatDateTime, formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { usePendingFor } from "@/lib/offline/provider";
import { useDocuments, usePatient, usePatientItems, useUploadDocument } from "@/lib/queries";

export const MAX_UPLOAD_BYTES = 20 * 1024 * 1024;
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
  const { m, p, t, tag } = useI18n();
  const documents = useDocuments(patient.id);
  const items = usePatientItems(patient.id, documents.data);
  const pending = usePendingFor(patient.id).documents;
  return (
    <>
      <IdentityBar patient={patient} allergies={items.data ? allergyState(items.data, undefined) : null} />
      <div className="mx-auto grid max-w-6xl gap-8 px-4 py-6 sm:px-6 lg:grid-cols-[22rem_minmax(0,1fr)]">
        <UploadPanel patientId={patient.id} />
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
            <ul className="divide-y divide-line rounded-card border border-line bg-surface">
              {documents.data.map((d) => {
                const unverified = (items.data ?? []).filter((i) => i.source_document_id === d.id && !i.verified).length;
                return (
                  <li key={d.id} className="flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-3">
                    <div className="min-w-0 flex-1">
                      <p className="text-dense font-medium">{m.documents.types[d.doc_type]}</p>
                      <p className="truncate text-micro text-ink-3">
                        <span className="tabular">{formatDateTime(d.created_at, tag)}</span>
                        {d.filename ? <> · <span lang="en">{d.filename}</span></> : null}
                      </p>
                    </div>
                    <DocStatus status={d.status} />
                    {d.status === "extracted" ? (
                      <ButtonLink href={`/reception/verify/${d.id}`} size="sm" variant="primary">
                        <ListChecks aria-hidden />
                        {unverified > 0 ? p(unverified, m.documents.itemsToVerify) : m.documents.verifyNow}
                      </ButtonLink>
                    ) : null}
                    {d.status === "verified" ? (
                      <Link href={`/reception/verify/${d.id}`} className="text-label text-primary underline underline-offset-2">
                        {m.common.open}
                      </Link>
                    ) : null}
                    {d.status === "failed" ? (
                      <p className="w-full text-micro text-warning">{t(m.documents.failedHint, { reason: d.filename ?? m.documents.types[d.doc_type] })}</p>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          ) : null}
        </section>
      </div>
    </>
  );
}

function UploadPanel({ patientId }: { patientId: string }) {
  const { m, t, tag } = useI18n();
  const upload = useUploadDocument(patientId);
  const { notify } = useToast();
  const [docType, setDocType] = useState<DocumentType | null>(null);
  const [typeError, setTypeError] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const [current, setCurrent] = useState<string | null>(null);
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
    for (const file of Array.from(files)) {
      if (!ACCEPT.split(",").includes(file.type)) {
        errs.push(t(m.documents.badType, { name: file.name }));
        continue;
      }
      if (file.size > MAX_UPLOAD_BYTES) {
        errs.push(t(m.documents.tooLarge, { name: file.name, limit: formatSize(MAX_UPLOAD_BYTES, tag) }));
        continue;
      }
      setCurrent(file.name);
      try {
        const res = await upload.mutateAsync({ file, docType });
        if (res.queued) notify(m.sync.savedLocally, `${file.name} · ${formatSize(file.size, tag)}`);
      } catch (err) {
        errs.push(`${file.name}: ${err instanceof Error ? err.message : "?"}`);
      }
    }
    setCurrent(null);
    setProblems(errs);
  };

  return (
    <section id="upload" aria-labelledby="upload-h" className="flex flex-col gap-4 self-start rounded-card border border-line bg-surface p-4">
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
        <Button variant="primary" onClick={() => pick(cameraRef)} busy={upload.isPending} className="pointer-fine:hidden">
          <Camera aria-hidden />
          {m.documents.takePhoto}
        </Button>
        <Button onClick={() => pick(fileRef)} busy={upload.isPending}>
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
        onChange={(e) => {
          void onFiles(e.target.files);
          e.target.value = "";
        }}
      />
      {current ? (
        <p role="status" className="text-dense text-ink-2">
          {t(m.documents.uploading, { name: current })}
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
