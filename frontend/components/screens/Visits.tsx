"use client";

import { useQuery } from "@tanstack/react-query";
import { FileUp, Search } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { sexLabel } from "@/components/clinical/IdentityBar";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Field, Input, Textarea } from "@/components/ui/Field";
import { Segmented } from "@/components/ui/Segmented";
import { StatusTag } from "@/components/ui/StatusTag";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/Table";
import { ApiError } from "@/lib/api/client";
import { listPatients } from "@/lib/api/patients";
import { importVisits, type ImportResult, type Visit, type VisitSource, type VisitStatus } from "@/lib/api/platform";
import type { Patient } from "@/lib/api/types";
import { ageFromDob } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { useCreateVisit } from "@/lib/queries";
import { useQueryClient } from "@tanstack/react-query";
import type { WorkOption } from "@/lib/work-context";

export function useDebounced<T>(value: T, ms = 300): T {
  const [v, setV] = useState(value);
  useEffect(() => {
    const id = setTimeout(() => setV(value), ms);
    return () => clearTimeout(id);
  }, [value, ms]);
  return v;
}

export function VisitStatusTag({ status }: { status: VisitStatus }) {
  const { m } = useI18n();
  const tone = status === "called" ? "info" : status === "in_consult" ? "pencil" : status === "no_show" ? "warning" : "neutral";
  return (
    <StatusTag size="sm" tone={tone} icon="none">
      {m.visit.status[status]}
    </StatusTag>
  );
}

/** Large, monospaced token label; the number staff call out. */
export function TokenLabel({ label, size = "md" }: { label: string; size?: "md" | "xl" }) {
  return (
    <span data-testid="token-label" className={size === "xl" ? "font-mono text-[2.75rem] leading-none font-semibold tabular text-ink" : "font-mono text-data font-semibold tabular"}>
      {label}
    </span>
  );
}

function errorText(err: unknown, m: ReturnType<typeof useI18n>["m"]): string {
  if (err instanceof ApiError) {
    const known = (m.visit.errors as Record<string, string>)[err.code];
    if (known) return known;
    if (err.isNetwork) return m.visit.errors.network;
    return `${m.visit.errors.generic} (${err.status} ${err.code})`;
  }
  return m.visit.errors.generic;
}

/**
 * Register today's visit and issue a token. Search first (name, or exact
 * UHID, phone or ABHA) so the token goes to an existing record; the token
 * confirmation is large enough to read across the counter.
 */
export function VisitDialog({
  open,
  onOpenChange,
  context,
  patient: fixedPatient,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  context: WorkOption;
  patient?: Patient | null;
}) {
  const { m } = useI18n();
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={m.visit.newTitle}
      description={`${context.facility.name} · ${context.department.name}`}
      size="md"
    >
      {open ? <VisitForm context={context} fixedPatient={fixedPatient ?? null} onDone={() => onOpenChange(false)} /> : null}
    </Dialog>
  );
}

function VisitForm({
  context,
  fixedPatient,
  onDone,
}: {
  context: WorkOption;
  fixedPatient: Patient | null;
  onDone: () => void;
}) {
  const { m, t } = useI18n();
  const [query, setQuery] = useState("");
  const q = useDebounced(query);
  const [patient, setPatient] = useState<Patient | null>(fixedPatient);
  const [complaint, setComplaint] = useState("");
  const [source, setSource] = useState<VisitSource>("walk_in");
  const [tried, setTried] = useState(false);
  const [issued, setIssued] = useState<Visit | null>(null);
  const create = useCreateVisit();
  const searchRef = useRef<HTMLInputElement>(null);
  const results = useQuery({
    queryKey: ["patients", 0, q],
    queryFn: () => listPatients(0, q, 8),
    enabled: !fixedPatient && q.trim().length >= 2,
  });

  if (issued) {
    return (
      <div className="flex flex-col items-start gap-4" role="status">
        <p className="text-dense text-ink-2">{t(m.visit.issuedFor, { name: patient?.full_name ?? "" })}</p>
        <div className="flex flex-col gap-1 rounded-card border border-line bg-sunken px-5 py-4">
          <span className="text-label text-ink-2">{m.visit.token}</span>
          <TokenLabel label={issued.token_label} size="xl" />
        </div>
        <p className="text-micro text-ink-3">{m.visit.issuedHint}</p>
        <div className="flex gap-2 self-end">
          <Button onClick={() => window.print()}>{m.common.print}</Button>
          <Button variant="primary" onClick={onDone}>
            {m.common.close}
          </Button>
        </div>
      </div>
    );
  }

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setTried(true);
    if (!patient) {
      searchRef.current?.focus();
      return;
    }
    try {
      const v = await create.mutateAsync({
        patient_id: patient.id,
        department_id: context.department.id,
        complaint: complaint.trim() || null,
        source,
      });
      setIssued(v);
    } catch {
      /* shown below */
    }
  };

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-5">
      {patient ? (
        <div className="flex items-start justify-between gap-3 rounded-control border border-line bg-sunken px-3 py-2">
          <div>
            <p className="text-body font-medium">{patient.full_name}</p>
            <p className="font-mono text-micro text-ink-3">
              {[patient.uhid, patient.age ?? ageFromDob(patient.date_of_birth ?? null), sexLabel(patient.sex ?? patient.gender, m)]
                .filter((x) => x !== null && x !== undefined && x !== "")
                .join(" · ")}
            </p>
          </div>
          {!fixedPatient ? (
            <Button size="sm" variant="quiet" onClick={() => setPatient(null)}>
              {m.visit.changePatient}
            </Button>
          ) : null}
        </div>
      ) : (
        <Field label={m.visit.findPatient} hint={m.visit.findHint} error={tried ? m.visit.patientRequired : null} required>
          <span className="relative block">
            <Search aria-hidden className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-3" />
            <Input
              ref={searchRef}
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              autoComplete="off"
              className="pl-9"
              autoFocus
            />
          </span>
        </Field>
      )}
      {!patient && q.trim().length >= 2 ? (
        <div aria-live="polite">
          {results.isPending ? <p className="text-dense text-ink-3">{m.common.loading}</p> : null}
          {results.data && results.data.rows.length === 0 ? (
            <p className="text-dense text-ink-2">{t(m.visit.noMatch, { query: q })}</p>
          ) : null}
          {results.data && results.data.rows.length > 0 ? (
            <ul className="divide-y divide-line rounded-control border border-line" aria-label={m.visit.results}>
              {results.data.rows.map((p) => (
                <li key={p.id}>
                  <button type="button" className="flex min-h-11 w-full items-center gap-3 px-3 py-1.5 text-left hover:bg-sunken" onClick={() => setPatient(p)}>
                    <span className="flex-1">
                      <span className="block text-dense font-medium">{p.full_name}</span>
                      <span className="block font-mono text-micro text-ink-3">{[p.uhid, p.phone].filter(Boolean).join(" · ")}</span>
                    </span>
                    <span className="text-label text-primary">{m.visit.choose}</span>
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}
      <Field label={m.visit.complaint} hint={m.visit.complaintHint}>
        <Textarea value={complaint} onChange={(e) => setComplaint(e.target.value)} rows={2} maxLength={2000} />
      </Field>
      <Field label={m.visit.source}>
        <Segmented<VisitSource>
          value={source}
          onValueChange={setSource}
          options={(["walk_in", "appointment", "scan_share"] as const).map((s) => ({ value: s, label: m.visit.sources[s] }))}
        />
      </Field>
      {create.error ? (
        <p role="alert" className="rounded-control border border-warning/40 bg-warning-surface px-3 py-2 text-dense">
          {errorText(create.error, m)}
        </p>
      ) : null}
      <div className="flex justify-end gap-2 border-t border-line pt-4">
        <Button onClick={onDone}>{m.common.cancel}</Button>
        <Button type="submit" variant="primary" busy={create.isPending}>
          {m.visit.issue}
        </Button>
      </div>
    </form>
  );
}

/**
 * CSV token import. Always checked first (dry run predicts tokens and lists
 * row errors without writing); only then can the import run.
 */
export function ImportDialog({
  open,
  onOpenChange,
  context,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  context: WorkOption;
}) {
  const { m } = useI18n();
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title={m.importCsv.title} description={`${context.facility.name} · ${context.department.name}`} size="lg">
      {open ? <ImportForm context={context} onDone={() => onOpenChange(false)} /> : null}
    </Dialog>
  );
}

function ImportForm({ context, onDone }: { context: WorkOption; onDone: () => void }) {
  const { m, p, t } = useI18n();
  const qc = useQueryClient();
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ImportResult | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const run = async (dryRun: boolean) => {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const r = await importVisits(context.department.id, file, dryRun);
      if (dryRun) setPreview(r);
      else {
        setResult(r);
        void qc.invalidateQueries({ queryKey: ["queue"] });
      }
    } catch (err) {
      setError(errorText(err, m));
    } finally {
      setBusy(false);
    }
  };

  const shown = result ?? preview;
  return (
    <div className="flex flex-col gap-4">
      <p className="text-dense text-ink-2">{m.importCsv.intro}</p>
      <div className="flex flex-wrap items-center gap-3">
        <Button onClick={() => inputRef.current?.click()}>
          <FileUp aria-hidden />
          {m.importCsv.choose}
        </Button>
        <span className="text-dense text-ink-2" lang="en">
          {file ? file.name : m.importCsv.noFile}
        </span>
        <input
          ref={inputRef}
          type="file"
          accept=".csv,text/csv"
          className="sr-only"
          tabIndex={-1}
          aria-label={m.importCsv.choose}
          onChange={(e) => {
            setFile(e.target.files?.[0] ?? null);
            setPreview(null);
            setResult(null);
            e.target.value = "";
          }}
        />
      </div>
      {error ? (
        <p role="alert" className="rounded-control border border-warning/40 bg-warning-surface px-3 py-2 text-dense">
          {error}
        </p>
      ) : null}
      {shown ? (
        <div role="status" className="flex flex-col gap-3">
          <p className="text-body font-medium">
            {result
              ? p(result.created, m.importCsv.created)
              : t(m.importCsv.preview, { count: shown.tokens.length, errors: shown.errors.length })}
          </p>
          {shown.tokens.length > 0 ? (
            <p className="flex flex-wrap gap-1.5 font-mono text-label">
              {shown.tokens.slice(0, 40).map((tk) => (
                <span key={tk} className="rounded-[4px] border border-line px-1.5">
                  {tk}
                </span>
              ))}
              {shown.tokens.length > 40 ? <span className="text-ink-3">+{shown.tokens.length - 40}</span> : null}
            </p>
          ) : null}
          {shown.errors.length > 0 ? (
            <div className="max-h-64 overflow-auto rounded-control border border-line">
              <Table caption={m.importCsv.errors}>
                <THead>
                  <TR>
                    <TH numeric>{m.importCsv.row}</TH>
                    <TH>{m.importCsv.problem}</TH>
                  </TR>
                </THead>
                <TBody>
                  {shown.errors.map((e) => (
                    <TR key={`${e.row}-${e.code}`}>
                      <TD numeric>{e.row}</TD>
                      <TD>{(m.importCsv.codes as Record<string, string>)[e.code] ?? e.message}</TD>
                    </TR>
                  ))}
                </TBody>
              </Table>
            </div>
          ) : null}
        </div>
      ) : null}
      <div className="flex justify-end gap-2 border-t border-line pt-4">
        <Button onClick={onDone}>{result ? m.common.close : m.common.cancel}</Button>
        {!result ? (
          preview && preview.tokens.length > 0 ? (
            <Button variant="primary" busy={busy} onClick={() => void run(false)}>
              {p(preview.tokens.length, m.importCsv.run)}
            </Button>
          ) : (
            <Button variant="primary" busy={busy} disabled={!file} onClick={() => void run(true)}>
              {m.importCsv.check}
            </Button>
          )
        ) : null}
      </div>
    </div>
  );
}
