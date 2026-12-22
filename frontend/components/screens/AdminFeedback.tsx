"use client";

import { useState } from "react";
import { Segmented } from "@/components/ui/Segmented";
import { SkeletonText } from "@/components/ui/Skeleton";
import { EmptyState, QueryErrorState } from "@/components/ui/States";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/Table";
import type { FeedbackStats } from "@/lib/api/admin";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { useFeedbackStats } from "@/lib/queries";
import { Page, PageHeader } from "./PageHeader";

type Range = "7" | "30" | "90";

function sinceFor(days: Range): string {
  const d = new Date();
  d.setDate(d.getDate() - Number(days));
  return d.toISOString().slice(0, 10);
}

/**
 * What doctors say about the summaries. Two ranked single-hue bar lists
 * (counts by kind, by section) with the number at each bar's tip; the
 * latest notes below as a table. One series per chart, so no legend.
 */
export function FeedbackScreen() {
  const { m } = useI18n();
  const [range, setRange] = useState<Range>("30");
  const stats = useFeedbackStats(sinceFor(range));
  const kindLabel = (k: string) => (m.feedback.kinds as Record<string, string>)[k] ?? k;
  const sectionLabel = (k: string) => (m.feedbackStats.sections as Record<string, string>)[k] ?? k;
  return (
    <Page wide>
      <PageHeader
        meta={m.admin.title}
        title={m.feedbackStats.title}
        description={m.feedbackStats.intro}
        actions={
          <Segmented<Range>
            aria-label={m.feedbackStats.range}
            value={range}
            onValueChange={setRange}
            options={(["7", "30", "90"] as Range[]).map((d) => ({ value: d, label: m.feedbackStats.days[d] }))}
          />
        }
      />
      {stats.isPending ? <SkeletonText lines={6} /> : null}
      {stats.error ? <QueryErrorState error={stats.error} onRetry={() => void stats.refetch()} /> : null}
      {stats.data && total(stats.data) === 0 ? <EmptyState title={m.feedbackStats.empty} /> : null}
      {stats.data && total(stats.data) > 0 ? (
        <div className="flex flex-col gap-8">
          <div className="grid gap-6 md:grid-cols-2">
            <BarList title={m.feedbackStats.byKind} rows={stats.data.byKind} label={kindLabel} />
            <BarList title={m.feedbackStats.bySection} rows={stats.data.bySection} label={sectionLabel} />
          </div>
          <section aria-labelledby="fb-latest" className="flex flex-col gap-2">
            <h2 id="fb-latest" className="text-h3">
              {m.feedbackStats.latest}
            </h2>
            <p className="text-dense text-ink-2">{m.feedbackStats.notesPrivate}</p>
            <Latest rows={stats.data.latest} kindLabel={kindLabel} sectionLabel={sectionLabel} />
          </section>
        </div>
      ) : null}
    </Page>
  );
}

function total(s: FeedbackStats): number {
  return s.total;
}

/** Ranked horizontal bars: one hue, <= 24px thick, 4px rounded tip, square at the baseline. */
function BarList({
  title,
  rows,
  label,
}: {
  title: string;
  rows: { key: string; count: number }[];
  label: (k: string) => string;
}) {
  const { tag } = useI18n();
  const sorted = [...rows].sort((a, b) => b.count - a.count);
  const max = Math.max(1, ...sorted.map((r) => r.count));
  const id = `bars-${title.replace(/\W+/g, "-")}`;
  return (
    <figure aria-labelledby={id} className="flex flex-col gap-3 rounded-card border border-line bg-surface p-4">
      <figcaption id={id} className="text-h3">
        {title}
      </figcaption>
      {/* A list is the table view: every bar's name and number is text. */}
      <ul className="flex flex-col gap-2.5">
        {sorted.map((r) => (
          <li key={r.key} className="grid grid-cols-[minmax(6rem,10rem)_minmax(0,1fr)] items-center gap-3 max-sm:grid-cols-1 max-sm:gap-1">
            <span className="truncate text-dense text-ink-2" title={label(r.key)}>
              {label(r.key)}
            </span>
            <span className="flex items-center gap-2" title={`${label(r.key)}: ${r.count}`}>
              <span
                aria-hidden
                className="h-4 rounded-r-[4px] bg-primary"
                style={{ width: `${Math.max(2, (r.count / max) * 100)}%`, maxWidth: "calc(100% - 3rem)" }}
              />
              <span className="tabular font-mono text-dense text-ink">{r.count.toLocaleString(tag)}</span>
            </span>
          </li>
        ))}
      </ul>
    </figure>
  );
}

function Latest({
  rows,
  kindLabel,
  sectionLabel,
}: {
  rows: FeedbackStats["latest"];
  kindLabel: (k: string) => string;
  sectionLabel: (k: string) => string;
}) {
  const { m, tag } = useI18n();
  if (rows.length === 0) return <p className="text-dense text-ink-2">{m.feedbackStats.noNotes}</p>;
  return (
    <div className="overflow-x-auto rounded-card border border-line bg-surface">
      <Table caption={m.feedbackStats.latest}>
        <THead>
          <TR>
            <TH>{m.admin.auditAt}</TH>
            <TH>{m.feedbackStats.kind}</TH>
            <TH>{m.feedbackStats.section}</TH>
            <TH>{m.feedback.note}</TH>
          </TR>
        </THead>
        <TBody>
          {rows.map((r) => (
            <TR key={r.id}>
              <TD className="tabular whitespace-nowrap text-ink-2">{formatDateTime(r.created_at, tag)}</TD>
              <TD>{kindLabel(r.kind)}</TD>
              <TD>
                {sectionLabel(r.section_key)}
                {r.item_index !== null && r.item_index !== undefined ? (
                  <span className="ml-1 text-micro text-ink-3">#{r.item_index + 1}</span>
                ) : null}
              </TD>
              <TD className="text-ink-2">{r.has_note ? m.feedbackStats.hasNote : "—"}</TD>
            </TR>
          ))}
        </TBody>
      </Table>
    </div>
  );
}
