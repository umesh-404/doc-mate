"use client";

import { ShieldCheck } from "lucide-react";
import { useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Field, Input, Textarea } from "@/components/ui/Field";
import { Select } from "@/components/ui/Select";
import { SkeletonText } from "@/components/ui/Skeleton";
import { useToast } from "@/components/ui/Toast";
import { ApiError } from "@/lib/api/client";
import {
  RELATIONSHIPS,
  REQUEST_KINDS,
  VERIFICATION_METHODS,
  type Relationship,
  type RequestKind,
  type VerificationMethod,
} from "@/lib/api/compliance";
import type { Patient } from "@/lib/api/types";
import { formatDate } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { useCreateDataRequest, usePatientRequests } from "@/lib/queries";
import { DueCell, RequestStatusTag } from "./DataRequests";

/**
 * Reception's side of the data-rights workflow: a small panel on the
 * patient record with this patient's requests and the "Log a data request"
 * action. Deciding is the grievance officer's job (admin screen).
 */
export function DataRightsPanel({ patient }: { patient: Patient }) {
  const { m } = useI18n();
  const [open, setOpen] = useState(false);
  const requests = usePatientRequests(patient.id);
  return (
    <section aria-labelledby="rights-h" className="flex flex-col gap-3 rounded-card border border-line bg-surface p-4" data-testid="data-rights">
      <h2 id="rights-h" className="text-h3">
        {m.dataRights.log.section}
      </h2>
      <p className="text-dense text-ink-2">{m.dataRights.log.sectionHint}</p>
      {requests.isPending ? <SkeletonText lines={2} /> : null}
      {requests.data && requests.data.length > 0 ? (
        <div className="flex flex-col gap-1">
          <h3 className="text-label text-ink-3">{m.dataRights.log.recent}</h3>
          <ul className="divide-y divide-line">
            {requests.data.slice(0, 5).map((r) => (
              <li key={r.id} className="flex flex-wrap items-center justify-between gap-2 py-1.5 text-dense">
                <span className="flex items-center gap-2">
                  {m.dataRights.kinds[r.kind]}
                  <RequestStatusTag status={r.status} size="sm" />
                </span>
                <span className="text-micro">
                  <DueCell request={r} />
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      {requests.data && requests.data.length === 0 ? <p className="text-micro text-ink-3">{m.dataRights.log.none}</p> : null}
      <Button className="self-start" onClick={() => setOpen(true)}>
        <ShieldCheck aria-hidden />
        {m.dataRights.log.action}
      </Button>
      <Dialog open={open} onOpenChange={setOpen} title={m.dataRights.log.title} description={m.dataRights.log.description} size="md">
        {open ? <LogForm patient={patient} onDone={() => setOpen(false)} /> : null}
      </Dialog>
    </section>
  );
}

function LogForm({ patient, onDone }: { patient: Patient; onDone: () => void }) {
  const { m, t, tag } = useI18n();
  const toast = useToast();
  const create = useCreateDataRequest(patient.id);
  const [kind, setKind] = useState<RequestKind | null>(null);
  const [relationship, setRelationship] = useState<Relationship>("self");
  const [name, setName] = useState("");
  const [contact, setContact] = useState("");
  const [method, setMethod] = useState<VerificationMethod | null>(null);
  const [details, setDetails] = useState("");
  const [nominee, setNominee] = useState({ name: "", relationship: "", contact: "" });
  const [tried, setTried] = useState(false);
  const formRef = useRef<HTMLFormElement>(null);

  const errors = {
    kind: !kind ? m.common.required : null,
    method: !method ? m.common.required : null,
    name: relationship !== "self" && !name.trim() ? m.dataRights.log.requesterNameRequired : null,
    nominee: kind === "nomination" && (!nominee.name.trim() || !nominee.relationship.trim()) ? m.dataRights.log.nomineeRequired : null,
  };
  const show = (e: string | null) => (tried ? e : null);

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setTried(true);
    if (Object.values(errors).some(Boolean)) {
      // Focus the first invalid control once React has rendered the errors.
      requestAnimationFrame(() => formRef.current?.querySelector<HTMLElement>("[aria-invalid='true']")?.focus());
      return;
    }
    try {
      const r = await create.mutateAsync({
        kind: kind!,
        verification_method: method!,
        requester_relationship: relationship,
        requester_name: relationship === "self" ? null : name.trim(),
        requester_contact: contact.trim() || null,
        details: details.trim() || null,
        nominee:
          kind === "nomination"
            ? { name: nominee.name.trim(), relationship: nominee.relationship.trim(), contact: nominee.contact.trim() || null }
            : null,
      });
      toast.notify(t(m.dataRights.log.logged, { date: formatDate(r.due_at, tag) }));
      onDone();
    } catch {
      /* shown below */
    }
  };

  return (
    <form ref={formRef} onSubmit={submit} noValidate className="flex flex-col gap-4">
      <p className="rounded-control border border-line bg-sunken px-3 py-2 text-dense">
        <span className="font-medium">{patient.full_name}</span>
        {patient.uhid ? <span className="ml-2 font-mono text-micro text-ink-3">{patient.uhid}</span> : null}
      </p>
      <Field label={m.dataRights.log.kind} required error={show(errors.kind)} hint={kind ? m.dataRights.kindHints[kind] : undefined}>
        <Select<RequestKind>
          value={kind}
          onValueChange={setKind}
          options={REQUEST_KINDS.map((k) => ({ value: k, label: m.dataRights.kinds[k] }))}
        />
      </Field>
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label={m.dataRights.log.relationship}>
          <Select<Relationship>
            value={relationship}
            onValueChange={setRelationship}
            options={RELATIONSHIPS.map((r) => ({ value: r, label: m.dataRights.relationships[r] }))}
          />
        </Field>
        <Field label={m.dataRights.log.contact}>
          <Input type="tel" inputMode="tel" autoComplete="off" value={contact} onChange={(e) => setContact(e.target.value)} maxLength={40} />
        </Field>
      </div>
      {relationship !== "self" ? (
        <Field label={m.dataRights.log.requesterName} required error={show(errors.name)}>
          <Input autoComplete="off" value={name} onChange={(e) => setName(e.target.value)} maxLength={120} />
        </Field>
      ) : null}
      <Field label={m.dataRights.log.method} hint={m.dataRights.log.methodHint} required error={show(errors.method)}>
        <Select<VerificationMethod>
          value={method}
          onValueChange={setMethod}
          options={VERIFICATION_METHODS.map((v) => ({ value: v, label: m.dataRights.methods[v] }))}
        />
      </Field>
      {kind === "nomination" ? (
        <fieldset className="flex flex-col gap-3 rounded-control border border-line p-3">
          <legend className="px-1 text-label font-medium">{m.dataRights.nominee}</legend>
          <div className="grid gap-3 sm:grid-cols-2">
            <Field label={m.dataRights.log.nomineeName} required error={show(errors.nominee)}>
              <Input autoComplete="off" value={nominee.name} onChange={(e) => setNominee({ ...nominee, name: e.target.value })} maxLength={120} />
            </Field>
            <Field label={m.dataRights.log.nomineeRelationship} required>
              <Input autoComplete="off" value={nominee.relationship} onChange={(e) => setNominee({ ...nominee, relationship: e.target.value })} maxLength={40} />
            </Field>
          </div>
          <Field label={m.dataRights.log.nomineeContact}>
            <Input type="tel" inputMode="tel" autoComplete="off" value={nominee.contact} onChange={(e) => setNominee({ ...nominee, contact: e.target.value })} maxLength={40} />
          </Field>
        </fieldset>
      ) : null}
      <Field label={m.dataRights.log.details}>
        <Textarea value={details} onChange={(e) => setDetails(e.target.value)} rows={3} maxLength={2000} />
      </Field>
      {create.error ? (
        <p role="alert" className="rounded-control border border-warning/40 bg-warning-surface px-3 py-2 text-dense">
          {create.error instanceof ApiError ? `${m.dataRights.errors.generic} (${create.error.status} ${create.error.code})` : m.dataRights.errors.generic}
        </p>
      ) : null}
      <div className="flex justify-end gap-2 border-t border-line pt-4">
        <Button onClick={onDone}>{m.common.cancel}</Button>
        <Button type="submit" variant="primary" busy={create.isPending}>
          {m.dataRights.log.submit}
        </Button>
      </div>
    </form>
  );
}
