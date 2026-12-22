"use client";

import { useState } from "react";
import { LabChart, LabTable, LabTile } from "@/components/clinical/LabCharts";
import { SourceViewerProvider } from "@/components/clinical/SourceViewer";
import { CitationChip } from "@/components/clinical/CitationChip";
import { LanguageSwitcher } from "@/components/shell/LanguageSwitcher";
import { Alert } from "@/components/ui/Alert";
import { ComboBox, DateField, NumberField } from "@/components/ui/AriaFields";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Dialog } from "@/components/ui/Dialog";
import { Field, Input } from "@/components/ui/Field";
import { IconButton } from "@/components/ui/IconButton";
import { Kbd } from "@/components/ui/Kbd";
import { Popover } from "@/components/ui/Popover";
import { Segmented } from "@/components/ui/Segmented";
import { Select } from "@/components/ui/Select";
import { Skeleton, SkeletonText } from "@/components/ui/Skeleton";
import { EmptyState, ErrorState, PendingBackend } from "@/components/ui/States";
import { StatusTag } from "@/components/ui/StatusTag";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/Table";
import { TabPanel, Tabs } from "@/components/ui/Tabs";
import { useToast } from "@/components/ui/Toast";
import { Tooltip } from "@/components/ui/Tooltip";
import { InkValue, PencilValue } from "@/components/ui/Values";
import type { ClinicalItem } from "@/lib/api/types";
import { useI18n } from "@/lib/i18n/client";
import { buildLabSeries } from "@/lib/labs/parse";
import { Printer } from "lucide-react";

/* Illustrative values for the component catalogue only (dev route). */
const SAMPLE: ClinicalItem[] = [
  { id: "a", kind: "observation", label: "HbA1c", value: "6.4", unit: "%", date: "2025-12-10", verified: true, source_document_id: "d1" },
  { id: "b", kind: "observation", label: "HbA1c", value: "7.1", unit: "%", date: "2026-06-12", verified: true, source_document_id: "d1" },
  { id: "c", kind: "observation", label: "HbA1c", value: "8.2", unit: "%", date: "2026-12-04", verified: false, source_document_id: "d2" },
  { id: "e", kind: "observation", label: "Creatinine", value: "1.1", unit: "mg/dL", date: "2026-06-12", verified: true, source_document_id: "d1" },
  { id: "f", kind: "observation", label: "Creatinine", value: "1.0", unit: "mg/dL", date: "2026-12-04", verified: true, source_document_id: "d2" },
];

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="flex flex-col gap-3 border-t border-line pt-4">
      <h2 className="text-h3">{title}</h2>
      {children}
    </section>
  );
}

function Catalogue() {
  const { m } = useI18n();
  const { notify } = useToast();
  const [sex, setSex] = useState<"M" | "F" | "O" | null>(null);
  const [age, setAge] = useState<number | null>(null);
  const [dob, setDob] = useState<string | null>(null);
  const [sel, setSel] = useState<"prescription" | "lab_report" | null>(null);
  const [combo, setCombo] = useState<string | null>(null);
  const [tab, setTab] = useState("one");
  const [open, setOpen] = useState(false);
  const [checked, setChecked] = useState(false);
  const { series } = buildLabSeries(SAMPLE, { sex: "F" });
  const hba1c = series.find((s) => s.key === "hba1c");
  const cite = (id: string) => ({ document_id: id, label: `${m.documents.types.lab_report} · 04 Dec 2026` });

  return (
    <div className="flex flex-col gap-6 bg-paper p-5 text-ink">
      <Section title="Type">
        <p className="text-display">Display 32</p>
        <p className="text-h1">{m.snapshot.title}</p>
        <p className="text-h2">{m.snapshot.sections.medications}</p>
        <p className="text-body">{m.verify.intro}</p>
        <p className="text-dense text-ink-2">{m.register.intro}</p>
        <p className="font-mono text-data">HbA1c 8.2 % · BP 150/94 mmHg · UHID 4F2A91C0</p>
      </Section>
      <Section title="Buttons">
        <div className="flex flex-wrap items-center gap-2">
          <Button variant="primary">{m.verify.confirm}</Button>
          <Button>{m.verify.edit}</Button>
          <Button variant="quiet">{m.common.cancel}</Button>
          <Button variant="danger">{m.verify.reject}</Button>
          <Button variant="primary" busy>
            {m.register.saving}
          </Button>
          <Button size="sm">{m.common.retry}</Button>
          <IconButton label={m.common.print}>
            <Printer aria-hidden />
          </IconButton>
          <Kbd>j</Kbd>
          <Kbd>k</Kbd>
        </div>
      </Section>
      <Section title="Fields">
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={m.register.fullName} hint={m.register.fullNameHint} required>
            <Input />
          </Field>
          <Field label={m.register.phone} error={m.register.phoneError}>
            <Input defaultValue="98765" />
          </Field>
          <Field label={m.register.sex} required>
            <Segmented value={sex} onValueChange={setSex} options={[{ value: "F", label: m.sex.F }, { value: "M", label: m.sex.M }, { value: "O", label: m.sex.O }]} />
          </Field>
          <Field label={m.register.age}>
            <NumberField value={age} onChange={setAge} minValue={0} maxValue={120} />
          </Field>
          <Field label={m.register.dob}>
            <DateField value={dob} onChange={setDob} />
          </Field>
          <Field label={m.documents.docType}>
            <Select value={sel} onValueChange={setSel} placeholder={m.documents.docType} options={[{ value: "prescription", label: m.documents.types.prescription }, { value: "lab_report", label: m.documents.types.lab_report }]} />
          </Field>
          <Field label="ComboBox">
            <ComboBox value={combo} onChange={setCombo} buttonLabel={m.common.open} options={[{ value: "a", label: "Metformin" }, { value: "b", label: "Telmisartan" }, { value: "c", label: "Atorvastatin" }]} />
          </Field>
          <Checkbox checked={checked} onCheckedChange={setChecked}>
            {m.verify.highAlertAck}
          </Checkbox>
        </div>
      </Section>
      <Section title="Status">
        <div className="flex flex-wrap gap-2">
          <StatusTag tone="critical">{m.snapshot.critical}</StatusTag>
          <StatusTag tone="warning">{m.snapshot.warning}</StatusTag>
          <StatusTag tone="normal">{m.documents.status.verified}</StatusTag>
          <StatusTag tone="info">{m.snapshot.info}</StatusTag>
          <StatusTag tone="pencil">{m.documents.status.extracted}</StatusTag>
          <StatusTag tone="neutral" icon="none">{m.documents.status.processing}</StatusTag>
          <StatusTag tone="offline">{m.sync.offline}</StatusTag>
        </div>
        <p className="text-body">
          <PencilValue label={m.snapshot.notVerified}>Metformin 500 mg BD</PencilValue>
          {"  "}
          <InkValue label={m.snapshot.verified} showTick>
            Telmisartan 40 mg OD
          </InkValue>
          {"  "}
          <CitationChip citation={cite("d1")} />
        </p>
      </Section>
      <Section title="Alerts">
        <Alert level="critical" levelLabel={m.snapshot.critical} title={m.snapshot.alertKinds.allergy}>
          Penicillin allergy recorded; amoxicillin prescribed.
        </Alert>
        <Alert level="warning" levelLabel={m.snapshot.warning} title={m.snapshot.alertKinds.abnormal_lab}>
          HbA1c 8.2 % (H).
        </Alert>
        <Alert level="info" levelLabel={m.snapshot.info} title={m.snapshot.alertKinds.missing_data}>
          {m.snapshot.allergyUnknown}
        </Alert>
      </Section>
      <Section title="Lab trend">
        {hba1c ? (
          <div className="grid gap-4 lg:grid-cols-[14rem_1fr]">
            <div className="overflow-hidden rounded-card border border-line">
              <LabTile series={hba1c} selected onSelect={() => {}} citationFor={cite} />
            </div>
            <div className="rounded-card border border-line bg-surface p-4">
              <LabChart series={hba1c} />
              <LabTable series={hba1c} citationFor={cite} />
            </div>
          </div>
        ) : null}
      </Section>
      <Section title="Table, tabs">
        <Tabs value={tab} onValueChange={setTab} aria-label="Demo" tabs={[{ value: "one", label: m.labs.chart }, { value: "two", label: m.labs.table }]}>
          <TabPanel value="one" className="pt-3">
            <Table caption="Demo">
              <THead>
                <TR>
                  <TH>{m.labs.date}</TH>
                  <TH numeric>{m.labs.value}</TH>
                </TR>
              </THead>
              <TBody>
                <TR>
                  <TD>04 Dec 2026</TD>
                  <TD numeric>8.2</TD>
                </TR>
              </TBody>
            </Table>
          </TabPanel>
          <TabPanel value="two" className="pt-3">
            <SkeletonText />
          </TabPanel>
        </Tabs>
      </Section>
      <Section title="Overlays">
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => setOpen(true)}>Dialog</Button>
          <Popover title={m.header.helpTitle} trigger={<Button>Popover</Button>}>
            <p className="text-dense">{m.header.helpBody}</p>
          </Popover>
          <Tooltip content={m.common.print}>
            <Button>Tooltip</Button>
          </Tooltip>
          <Button onClick={() => notify(m.auth.passwordChanged)}>Toast</Button>
        </div>
        <Dialog open={open} onOpenChange={setOpen} title={m.verify.rejectTitle} footer={<Button onClick={() => setOpen(false)}>{m.common.close}</Button>}>
          <p>{m.verify.highAlertHint}</p>
        </Dialog>
      </Section>
      <Section title="States">
        <Skeleton className="h-6 w-64" />
        <EmptyState title={m.patients.emptyTitle} body={m.patients.emptyBody} />
        <ErrorState what={m.states.loadErrorTitle} safe={m.states.loadErrorSafe} action={m.states.loadErrorAction} onRetry={() => {}} />
        <PendingBackend feature="GET /queue" />
      </Section>
    </div>
  );
}

export function DesignSystem() {
  return (
    <SourceViewerProvider>
      <main id="main" className="min-h-dvh">
        <header className="flex h-header items-center gap-3 border-b border-line bg-surface px-4">
          <h1 className="text-dense font-semibold">Doc-mate · Ward ledger</h1>
          <span className="ml-auto">
            <LanguageSwitcher />
          </span>
        </header>
        <div className="grid xl:grid-cols-2">
          <div data-theme="light" className="border-line xl:border-r">
            <Catalogue />
          </div>
          <div data-theme="dark">
            <Catalogue />
          </div>
        </div>
      </main>
    </SourceViewerProvider>
  );
}
