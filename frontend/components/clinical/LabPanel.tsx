"use client";

import { useMemo, useState } from "react";
import type { Citation, ClinicalItem, DocumentRead } from "@/lib/api/types";
import { formatDate } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { buildLabSeries, type LabSeries } from "@/lib/labs/parse";
import { useShortcuts } from "@/lib/shortcuts";
import { CitationChip } from "./CitationChip";
import { FlagGlyph, formatRange, LabChart, LabTable, LabTile } from "./LabCharts";

/**
 * Results panel: one tile per analyte (flagged first), the selected
 * analyte's chart or table, and a list of observations that cannot be
 * charted (no date, non-numeric) so nothing silently disappears.
 */
export function LabPanel({
  items,
  documents,
  sex,
}: {
  items: readonly ClinicalItem[];
  documents: readonly DocumentRead[];
  sex?: string | null;
}) {
  const { m, t, tag } = useI18n();
  const { series, unplotted } = useMemo(() => buildLabSeries(items, { sex }), [items, sex]);
  const [selectedKey, setSelectedKey] = useState<string | null>(null);
  const [view, setView] = useState<"chart" | "table">("chart");
  const selected: LabSeries | undefined =
    series.find((s) => `${s.key}|${s.unit}` === selectedKey) ?? series.find((s) => s.points.length > 1) ?? series[0];

  const docLabel = useMemo(() => {
    const map = new Map(documents.map((d) => [d.id, d]));
    return (id: string): Citation => {
      const d = map.get(id);
      return {
        document_id: id,
        label: d ? `${m.documents.types[d.doc_type]} · ${formatDate(d.created_at, tag)}` : m.citation.viewerTitle,
      };
    };
  }, [documents, m, tag]);

  const idx = selected ? series.indexOf(selected) : -1;
  useShortcuts({
    "]": () => series[idx + 1] && setSelectedKey(`${series[idx + 1]!.key}|${series[idx + 1]!.unit}`),
    "[": () => series[idx - 1] && setSelectedKey(`${series[idx - 1]!.key}|${series[idx - 1]!.unit}`),
  });

  if (series.length === 0 && unplotted.length === 0) {
    return <p className="text-dense text-ink-3">{m.labs.empty}</p>;
  }

  return (
    <div className="flex flex-col gap-4">
      {series.length > 0 ? (
        <div className="overflow-hidden rounded-card border border-line bg-surface">
          <div className="-mr-px -mb-px grid grid-cols-[repeat(auto-fill,minmax(10rem,1fr))] [&>*]:border-r [&>*]:border-b [&>*]:border-line">
          {series.map((s) => (
            <LabTile
              key={`${s.key}|${s.unit}`}
              series={s}
              selected={s === selected}
              onSelect={() => setSelectedKey(`${s.key}|${s.unit}`)}
              citationFor={docLabel}
            />
          ))}
        </div>
        </div>
      ) : null}

      {selected ? (
        <section aria-labelledby="lab-detail-heading" className="rounded-card border border-line bg-surface p-4">
          <div className="mb-2 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-2">
            <div>
              <h3 id="lab-detail-heading" className="text-h3" lang="en">
                {selected.label} <span className="font-normal text-ink-3">({selected.unit})</span>
              </h3>
              <p className="text-micro text-ink-3">
                {selected.range
                  ? `${t(m.labs.ref, { range: formatRange(selected.range, selected.unit, tag) ?? "" })} · ${selected.range.source === "report" ? m.labs.refReport : m.labs.refTypical}`
                  : m.labs.noRange}
              </p>
            </div>
            <div role="group" aria-label={selected.label} className="inline-flex rounded-control border border-line p-0.5">
              {(["chart", "table"] as const).map((v) => (
                <button
                  key={v}
                  type="button"
                  aria-pressed={view === v}
                  onClick={() => setView(v)}
                  className="min-h-target rounded-[4px] px-3 text-label text-ink-2 aria-pressed:bg-sunken aria-pressed:font-medium aria-pressed:text-ink"
                >
                  {v === "chart" ? m.labs.chart : m.labs.table}
                </button>
              ))}
            </div>
          </div>
          {view === "chart" ? <LabChart series={selected} /> : <LabTable series={selected} citationFor={docLabel} />}
        </section>
      ) : null}

      {unplotted.length > 0 ? (
        <section aria-labelledby="unplotted-heading">
          <h3 id="unplotted-heading" className="mb-1 text-label text-ink-2">
            {m.labs.unplotted}
          </h3>
          <ul className="divide-y divide-line rounded-card border border-line bg-surface">
            {unplotted.map((u) => (
              <li key={u.itemId} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 px-3 py-2 text-dense">
                <span className="font-medium" lang="en">{u.label}</span>
                <span className={u.verified ? "font-mono" : "pencil font-mono"}>
                  {u.rawValue}
                  {u.unit ? ` ${u.unit}` : ""}
                </span>
                {u.flag ? <FlagGlyph flag={u.flag} /> : null}
                <span className="text-micro text-ink-3">
                  {u.date ? formatDate(u.date, tag) : null}
                  {u.date ? " · " : null}
                  {u.reason === "no_date" ? m.labs.unplottedNoDate : m.labs.unplottedText}
                </span>
                <CitationChip citation={{ ...docLabel(u.documentId), page: u.page, bbox: u.bbox }} quote={`${u.label} ${u.rawValue}`} className="ml-auto" />
              </li>
            ))}
          </ul>
        </section>
      ) : null}
    </div>
  );
}

