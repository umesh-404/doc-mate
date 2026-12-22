"use client";

import { Download, Printer, RefreshCw } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Alert } from "@/components/ui/Alert";
import { Button } from "@/components/ui/Button";
import { Select } from "@/components/ui/Select";
import { Skeleton, SkeletonText } from "@/components/ui/Skeleton";
import { EmptyState, QueryErrorState } from "@/components/ui/States";
import { StatusTag } from "@/components/ui/StatusTag";
import { ApiError } from "@/lib/api/client";
import { getFhirBundle, type SummaryLang } from "@/lib/api/summary";
import type {
  ClinicalItem,
  Observation,
  DocumentRead,
  InteractionReport,
  Patient,
  Summary,
  SummaryAlert,
  SummaryItem,
  SummarySection,
} from "@/lib/api/types";
import { formatDateTime, formatRelative, toDate } from "@/lib/format";
import { nativeLabels } from "@/lib/i18n/config";
import { useI18n } from "@/lib/i18n/client";
import {
  useDocuments,
  useGenerateSummary,
  useInteractions,
  useObservations,
  usePatientItems,
  usePlainSummary,
  useSummary,
  useTranslatedSummary,
} from "@/lib/queries";
import { cn } from "@/lib/utils";
import { allergyState } from "./allergies";
import { CitationChip } from "./CitationChip";
import { FeedbackControl } from "./Feedback";
import { VisitBar } from "./VisitBar";
import { IdentityBar } from "./IdentityBar";
import { LabPanel } from "./LabPanel";
import { SourceViewerProvider } from "./SourceViewer";

/**
 * The doctor's one-minute snapshot. Fixed reading order, chosen for safety:
 * identity and allergies (pinned), alerts, current medicines, problems,
 * results, visits. Every line shows its source; unverified values are pencil.
 */
export function Snapshot({ patient, visitId }: { patient: Patient; visitId?: string | null }) {
  const { m } = useI18n();
  const documents = useDocuments(patient.id);
  const items = usePatientItems(patient.id, documents.data);
  const observations = useObservations(patient.id);
  const [polling, setPolling] = useState(false);
  const summary = useSummary(patient.id, polling);
  const interactions = useInteractions(patient.id);
  const [lang, setLang] = useState<SummaryLang>("en");
  const translated = useTranslatedSummary(patient.id, lang === "en" ? null : lang);
  const generate = useGenerateSummary(patient.id);
  const [pollStartedAt, setPollStartedAt] = useState<number | null>(null);

  const noSummary = summary.error instanceof ApiError && summary.error.status === 404 && !summary.error.isMissingEndpoint;
  const shown: Summary | undefined = lang !== "en" && translated.data ? translated.data : summary.data;
  // Feedback always refers to the persisted source summary (the translated
  // view returns the source id as well).
  const summaryId = summary.data?.id;

  // Stop polling once a summary newer than the request arrives (or after 3 minutes).
  useEffect(() => {
    if (!polling || pollStartedAt === null) return;
    const generated = summary.data ? toDate(summary.data.generated_at)?.getTime() ?? 0 : 0;
    if (generated >= pollStartedAt - 5000) {
      const id = setTimeout(() => setPolling(false), 0);
      return () => clearTimeout(id);
    }
    const id = setTimeout(() => setPolling(false), Math.max(0, pollStartedAt + 180_000 - Date.now()));
    return () => clearTimeout(id);
  }, [polling, pollStartedAt, summary.data]);

  const prepare = () => {
    generate.mutate(undefined, {
      onSuccess: () => {
        setPollStartedAt(Date.now());
        setPolling(true);
      },
    });
  };

  const allergies = useMemo(
    () => (items.data || summary.data || summary.isError ? allergyState(items.data, summary.data) : null),
    [items.data, summary.data, summary.isError],
  );

  return (
    <SourceViewerProvider>
      <IdentityBar
        patient={patient}
        allergies={allergies}
        actions={
          <>
            <Button size="sm" variant="quiet" onClick={() => window.print()} className="max-sm:hidden">
              <Printer aria-hidden />
              {m.common.print}
            </Button>
            <FhirButton patientId={patient.id} />
          </>
        }
      />
      <div className="mx-auto grid max-w-[90rem] gap-6 px-4 py-5 sm:px-6 lg:grid-cols-[minmax(0,1fr)_20rem]">
        <div className="flex min-w-0 flex-col gap-7">
          {visitId ? <VisitBar visitId={visitId} /> : null}
          <SummaryStatus
            summary={summary.data}
            documents={documents.data}
            loading={summary.isPending}
            preparing={polling || generate.isPending}
            onPrepare={prepare}
            lang={lang}
            onLang={setLang}
          />
          {summary.error && !noSummary ? (
            <QueryErrorState error={summary.error} onRetry={() => void summary.refetch()} />
          ) : null}
          {noSummary && !polling ? (
            <EmptyState
              title={m.snapshot.noSummaryTitle}
              body={m.snapshot.noSummaryBody}
              action={
                <Button variant="primary" onClick={prepare} busy={generate.isPending}>
                  {m.snapshot.prepare}
                </Button>
              }
            />
          ) : null}

          <AlertsSection summary={shown} interactions={interactions.data} loading={summary.isPending} />

          <SectionBlock id="medications" title={m.snapshot.sections.medications}>
            <SummaryList section={section(shown, "medications")} loading={summary.isPending} summaryId={summaryId} />
          </SectionBlock>

          <SectionBlock id="problems" title={m.snapshot.sections.problems}>
            <SummaryList section={section(shown, "problems")} loading={summary.isPending} summaryId={summaryId} />
          </SectionBlock>

          <SectionBlock id="results" title={m.snapshot.sections.results}>
            <ResultsBlock
              patient={patient}
              items={observationItems(observations.data, observations.error, items.data)}
              itemsError={observations.error && !(observations.error instanceof ApiError && observations.error.isMissingEndpoint) ? observations.error : null}
              documents={documents.data ?? []}
              summary={shown}
              loading={observations.isPending && !observations.error}
              summaryId={summaryId}
            />
          </SectionBlock>

          <SectionBlock id="encounters" title={m.snapshot.sections.encounters}>
            <SummaryList section={section(shown, "encounters")} loading={summary.isPending} summaryId={summaryId} />
          </SectionBlock>

          {section(shown, "complaint")?.items.length ? (
            <SectionBlock id="complaint" title={m.snapshot.sections.complaint}>
              <SummaryList section={section(shown, "complaint")} loading={false} summaryId={summaryId} />
            </SectionBlock>
          ) : null}
        </div>
        <aside className="flex flex-col gap-5 lg:sticky lg:top-[calc(var(--spacing-header)+5rem)] lg:self-start" data-print-hide>
          <PlainSummaryPanel patientId={patient.id} preferred={patient.preferred_language} enabled={Boolean(summary.data)} />
          <DocumentsMini documents={documents.data} />
        </aside>
      </div>
    </SourceViewerProvider>
  );
}

function section(summary: Summary | undefined, key: SummarySection["key"]): SummarySection | undefined {
  return summary?.sections.find((s) => s.key === key);
}

function SectionBlock({ id, title, children }: { id: string; title: string; children: React.ReactNode }) {
  return (
    <section aria-labelledby={`sec-${id}`} className="flex flex-col gap-2.5">
      <h2 id={`sec-${id}`} className="border-b border-line pb-1.5 text-h2 text-ink">
        {title}
      </h2>
      {children}
    </section>
  );
}

/* ------------------------------------------------------------------ */

function SummaryStatus({
  summary,
  documents,
  loading,
  preparing,
  onPrepare,
  lang,
  onLang,
}: {
  summary: Summary | undefined;
  documents: DocumentRead[] | undefined;
  loading: boolean;
  preparing: boolean;
  onPrepare: () => void;
  lang: SummaryLang;
  onLang: (l: SummaryLang) => void;
}) {
  const { m, t, p, tag } = useI18n();
  if (loading) return <Skeleton className="h-6 w-80 max-w-full" />;
  const generatedAt = summary ? toDate(summary.generated_at) : null;
  const newer =
    generatedAt && documents
      ? documents.filter((d) => (toDate(d.created_at)?.getTime() ?? 0) > generatedAt.getTime()).length
      : 0;
  const unverified = documents?.filter((d) => d.status === "extracted").length ?? 0;
  // The server says when anything the summary drew on changed since: a
  // verification, an edit or a rejection, not only a new document.
  const stale = summary?.is_stale === true;
  return (
    <div className="flex flex-col gap-2" data-print-keep>
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        {summary && generatedAt ? (
          <p className="text-dense text-ink-2">
            <span title={formatDateTime(generatedAt, tag)}>
              {t(m.snapshot.generatedAt, { time: `${formatDateTime(generatedAt, tag)} (${formatRelative(generatedAt, tag)})` })}
            </span>
          </p>
        ) : null}
        {newer > 0 ? (
          <StatusTag tone="warning">{p(newer, m.snapshot.stale)}</StatusTag>
        ) : stale ? (
          <StatusTag tone="warning">{m.snapshot.staleRecord}</StatusTag>
        ) : null}
        {summary ? (
          <Button size="sm" variant={newer > 0 || stale ? "secondary" : "quiet"} onClick={onPrepare} busy={preparing} data-print-hide>
            <RefreshCw aria-hidden />
            {preparing ? m.snapshot.preparing : m.snapshot.regenerate}
          </Button>
        ) : null}
        {summary ? (
          <div className="ml-auto w-40" data-print-hide>
            <Select
              aria-label={m.snapshot.summaryLanguage}
              value={lang}
              onValueChange={onLang}
              options={(["en", "hi", "ta", "te"] as const).map((l) => ({ value: l, label: nativeLabels[l], lang: l }))}
            />
          </div>
        ) : null}
      </div>
      {preparing && !summary ? (
        <p role="status" className="text-dense text-ink-2">
          {m.snapshot.preparing}
        </p>
      ) : null}
      {unverified > 0 ? <p className="text-micro text-pencil">{p(unverified, m.snapshot.unverifiedDocs)}</p> : null}
      {summary?.grounding && summary.grounding.unsupported_count > 0 ? (
        <p className="text-micro text-warning">{p(summary.grounding.unsupported_count, m.snapshot.unsupported)}</p>
      ) : null}
    </div>
  );
}

/* ------------------------------------------------------------------ */

function AlertsSection({
  summary,
  interactions,
  loading,
}: {
  summary: Summary | undefined;
  interactions: InteractionReport | undefined;
  loading: boolean;
}) {
  const { m, t, tag } = useI18n();
  const alerts: SummaryAlert[] = [...(summary?.alerts ?? [])];
  const flags = section(summary, "flags")?.items ?? [];
  const order = { critical: 0, warning: 1, info: 2 } as const;
  alerts.sort((a, b) => order[a.level] - order[b.level]);
  const levelLabel = (l: SummaryAlert["level"]) =>
    l === "critical" ? m.snapshot.critical : l === "warning" ? m.snapshot.warning : m.snapshot.info;
  const sevLevel = (s: string): SummaryAlert["level"] =>
    s === "contraindicated" || s === "major" ? "critical" : s === "moderate" ? "warning" : "info";
  const empty =
    alerts.length === 0 &&
    flags.length === 0 &&
    (interactions?.interactions.length ?? 0) === 0 &&
    (interactions?.allergy_conflicts.length ?? 0) === 0;

  return (
    <SectionBlock id="alerts" title={m.snapshot.sections.alerts}>
      {loading ? <Skeleton className="h-14 w-full" /> : null}
      {!loading && empty ? <p className="text-dense text-ink-3">{m.snapshot.sectionEmpty}</p> : null}
      <div className="flex flex-col gap-2">
        {interactions?.allergy_conflicts.map((c, i) => (
          <Alert key={`ac-${i}`} level="critical" levelLabel={m.snapshot.critical} attention title={t(m.snapshot.allergyConflict, { medication: c.medication, allergen: c.allergen })}>
            <p>{c.note}</p>
            <p className="mt-1 text-micro text-ink-3">{c.source}</p>
          </Alert>
        ))}
        {alerts.map((a, i) => (
          <Alert
            key={`al-${i}`}
            level={a.level}
            levelLabel={levelLabel(a.level)}
            attention={a.level === "critical"}
            title={m.snapshot.alertKinds[a.kind]}
            actions={a.citations.map((c) => (
              <CitationChip key={c.document_id + c.label} citation={c} quote={a.text} />
            ))}
          >
            {a.text}
          </Alert>
        ))}
        {interactions?.interactions.map((x, i) => (
          <Alert
            key={`ix-${i}`}
            level={sevLevel(x.severity)}
            levelLabel={levelLabel(sevLevel(x.severity))}
            title={`${m.snapshot.alertKinds.interaction}: ${x.drug_a} + ${x.drug_b} · ${m.snapshot.interactionSeverity[x.severity]}`}
          >
            <p>{x.description}</p>
            <p className="mt-1 text-micro text-ink-3">{x.source}</p>
          </Alert>
        ))}
        {flags.map((f, i) => (
          <Alert key={`fl-${i}`} level="info" levelLabel={m.snapshot.info} actions={f.citations.map((c) => <CitationChip key={c.document_id + c.label} citation={c} quote={f.text} />)}>
            {f.text}
          </Alert>
        ))}
      </div>
      {interactions ? (
        <p className="text-micro text-ink-3">{t(m.snapshot.interactionsChecked, { time: formatDateTime(interactions.checked_at, tag) })}</p>
      ) : null}
    </SectionBlock>
  );
}

/* ------------------------------------------------------------------ */

function SummaryList({
  section: sec,
  loading,
  summaryId,
}: {
  section: SummarySection | undefined;
  loading: boolean;
  summaryId?: string;
}) {
  const { m } = useI18n();
  if (loading) return <SkeletonText lines={3} />;
  if (!sec || sec.items.length === 0) {
    return (
      <div className="flex flex-col gap-1">
        <p className="text-dense text-ink-3">{m.snapshot.sectionEmpty}</p>
        {sec && summaryId ? <FeedbackControl summaryId={summaryId} sectionKey={sec.key} itemIndex={null} variant="section" /> : null}
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-1">
      <ul className="divide-y divide-line">
        {sec.items.map((item, i) => (
          <SummaryRow key={i} item={item} summaryId={summaryId} sectionKey={sec.key} index={i} />
        ))}
      </ul>
      {summaryId ? <FeedbackControl summaryId={summaryId} sectionKey={sec.key} itemIndex={null} variant="section" /> : null}
    </div>
  );
}

function SummaryRow({
  item,
  summaryId,
  sectionKey,
  index,
}: {
  item: SummaryItem;
  summaryId?: string;
  sectionKey: string;
  index: number;
}) {
  const { m } = useI18n();
  const verified = Boolean(item.verified);
  const unsupported = item.grounded === false;
  return (
    <li className="grid gap-x-3 gap-y-1 py-2 sm:grid-cols-[minmax(0,1fr)_auto]">
      <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-1">
        {item.severity === "high" ? (
          <StatusTag size="sm" tone="warning">
            {m.snapshot.severity.high}
          </StatusTag>
        ) : null}
        <span className={cn("text-body text-ink", !verified && "pencil")}>{item.text}</span>
        {!verified ? <span className="text-micro whitespace-nowrap text-pencil">{m.snapshot.notVerified}</span> : null}
        {unsupported ? (
          <StatusTag size="sm" tone="warning" icon="unknown">
            {m.snapshot.unsupportedLine}
          </StatusTag>
        ) : null}
      </div>
      <div className="flex flex-wrap items-center gap-1 sm:justify-end">
        {item.citations.map((c) => (
          <CitationChip key={c.document_id + c.label} citation={c} quote={item.text} />
        ))}
        <FeedbackControl summaryId={summaryId} sectionKey={sectionKey} itemIndex={index} lineText={item.text} />
      </div>
    </li>
  );
}

/* ------------------------------------------------------------------ */

function ResultsBlock({
  patient,
  items,
  itemsError,
  documents,
  summary,
  loading,
  summaryId,
}: {
  patient: Patient;
  items: ClinicalItem[] | undefined;
  itemsError: unknown;
  documents: DocumentRead[];
  summary: Summary | undefined;
  loading: boolean;
  summaryId?: string;
}) {
  const { m } = useI18n();
  if (loading) return <Skeleton className="h-40 w-full" />;
  const hasObservations = items?.some((i) => i.kind === "observation");
  if (!hasObservations) {
    // No structured observations: show the summary's lab lines with sources,
    // never a chart parsed from prose.
    const labs = section(summary, "labs");
    return (
      <div className="flex flex-col gap-2">
        {itemsError ? <QueryErrorState error={itemsError} /> : null}
        {labs && labs.items.length > 0 ? <p className="text-micro text-ink-3">{m.labs.summaryOnly}</p> : null}
        <SummaryList section={labs} loading={false} summaryId={summaryId} />
      </div>
    );
  }
  return <LabPanel items={items ?? []} documents={documents} sex={patient.sex ?? patient.gender} />;
}

/* ------------------------------------------------------------------ */

function PlainSummaryPanel({ patientId, preferred, enabled }: { patientId: string; preferred: string; enabled: boolean }) {
  const { m } = useI18n();
  const initial = (["en", "hi", "ta", "te"] as const).includes(preferred as SummaryLang) ? (preferred as SummaryLang) : "en";
  const [lang, setLang] = useState<SummaryLang>(initial);
  const [open, setOpen] = useState(false);
  const plain = usePlainSummary(patientId, lang, enabled && open);
  return (
    <section aria-labelledby="plain-heading" className="rounded-card border border-line bg-surface p-4">
      <h2 id="plain-heading" className="text-h3">
        {m.snapshot.sections.plain}
      </h2>
      <div className="mt-2 flex items-center gap-2">
        <div className="w-36">
          <Select
            aria-label={m.snapshot.summaryLanguage}
            value={lang}
            onValueChange={setLang}
            options={(["en", "hi", "ta", "te"] as const).map((l) => ({ value: l, label: nativeLabels[l], lang: l }))}
          />
        </div>
        {!open ? (
          <Button size="sm" onClick={() => setOpen(true)} disabled={!enabled}>
            {m.common.open}
          </Button>
        ) : null}
      </div>
      {open && plain.isPending ? <SkeletonText lines={4} className="mt-3" /> : null}
      {open && plain.error ? <QueryErrorState error={plain.error} /> : null}
      {plain.data ? (
        <p lang={plain.data.language} className="mt-3 text-body whitespace-pre-line text-ink">
          {plain.data.text}
        </p>
      ) : null}
    </section>
  );
}

function DocumentsMini({ documents }: { documents: DocumentRead[] | undefined }) {
  const { m, tag } = useI18n();
  if (!documents) return null;
  return (
    <section aria-labelledby="docs-heading" className="rounded-card border border-line bg-surface p-4">
      <h2 id="docs-heading" className="text-h3">
        {m.documents.title}
      </h2>
      {documents.length === 0 ? <p className="mt-2 text-dense text-ink-3">{m.documents.empty}</p> : null}
      <ul className="mt-2 divide-y divide-line">
        {documents.slice(0, 12).map((d) => (
          <li key={d.id} className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 py-1.5">
            <CitationChip
              citation={{ document_id: d.id, label: `${m.documents.types[d.doc_type]} · ${formatDateTime(d.created_at, tag).split(",")[0]}` }}
            />
            <DocStatus status={d.status} />
          </li>
        ))}
      </ul>
    </section>
  );
}

export function DocStatus({ status }: { status: DocumentRead["status"] }) {
  const { m } = useI18n();
  const tone =
    status === "verified" ? "normal" : status === "extracted" ? "pencil" : status === "failed" ? "warning" : "neutral";
  return (
    <StatusTag size="sm" tone={tone} icon={status === "uploaded" || status === "processing" ? "none" : undefined}>
      {m.documents.status[status]}
    </StatusTag>
  );
}

function FhirButton({ patientId }: { patientId: string }) {
  const { m } = useI18n();
  const [busy, setBusy] = useState(false);
  return (
    <Button
      size="sm"
      variant="quiet"
      busy={busy}
      className="max-sm:hidden"
      onClick={async () => {
        setBusy(true);
        try {
          const blob = await getFhirBundle(patientId);
          const url = URL.createObjectURL(blob);
          const a = document.createElement("a");
          a.href = url;
          a.download = `patient-${patientId.slice(0, 8)}-fhir.json`;
          a.click();
          setTimeout(() => URL.revokeObjectURL(url), 1000);
        } finally {
          setBusy(false);
        }
      }}
    >
      <Download aria-hidden />
      {m.snapshot.exportFhir}
    </Button>
  );
}

/**
 * Observations as lab-series input. `GET /patients/{id}/observations` is the
 * source; on a server without it yet (404 route), fall back to the items of
 * readable documents so trends still appear.
 */
function observationItems(
  rows: Observation[] | undefined,
  error: unknown,
  fallback: ClinicalItem[] | undefined,
): ClinicalItem[] | undefined {
  if (error instanceof ApiError && error.isMissingEndpoint) return fallback?.filter((i) => i.review_status !== "rejected");
  if (!rows) return undefined;
  return rows.map((o) => ({
    id: o.id,
    kind: "observation",
    label: o.label,
    value: o.value,
    unit: o.unit,
    date: o.effective_date,
    confidence: o.confidence,
    verified: o.verified,
    source_document_id: o.source_document_id,
    review_status: o.review_status,
    data: { value_num: o.value_num, reference_range: o.reference_range, flag: o.flag, citation: o.citation },
  }));
}
