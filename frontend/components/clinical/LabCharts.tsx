"use client";

/**
 * Lab trend graphics, built to the dataviz mark specs:
 * - one series per chart (small multiples, never multi-colour or dual axes);
 * - 2px ink line, 8px markers with a 2px surface ring, hollow markers for
 *   values not yet verified;
 * - the reference range as a tinted band labelled at the right edge, and the
 *   y-axis always includes it (never auto-zoomed to the data);
 * - a true time axis; out-of-range points carry a status colour AND an H/L
 *   glyph; text uses ink tokens, never the series colour;
 * - crosshair + tooltip on hover/focus, and a table view for every chart.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import type { Citation } from "@/lib/api/types";
import { formatDate, formatMonth, formatNumber } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { type LabPoint, type LabSeries, yDomain } from "@/lib/labs/parse";
import { cn } from "@/lib/utils";
import { CitationChip } from "./CitationChip";

export function formatRange(range: LabSeries["range"], unit: string, tag: string): string | null {
  if (!range) return null;
  const f = (n: number) => formatNumber(n, tag);
  if (range.low !== undefined && range.high !== undefined) return `${f(range.low)}–${f(range.high)} ${unit}`;
  if (range.high !== undefined) return `≤ ${f(range.high)} ${unit}`;
  if (range.low !== undefined) return `≥ ${f(range.low)} ${unit}`;
  return null;
}

function pointColour(p: LabPoint): string {
  return p.flag ? "var(--warning-marker)" : "var(--ink)";
}

function useWidth<T extends HTMLElement>(): [React.RefObject<T | null>, number] {
  const ref = useRef<T>(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([entry]) => setWidth(Math.round(entry?.contentRect.width ?? 0)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, width];
}

/* ------------------------------------------------------------------ */
/* Sparkline (inside a lab tile)                                       */
/* ------------------------------------------------------------------ */

export function Sparkline({ series, width = 120, height = 32 }: { series: LabSeries; width?: number; height?: number }) {
  const pts = series.points.slice(-12);
  const [lo, hi] = yDomain({ points: pts, range: series.range });
  const t0 = pts[0]?.time ?? 0;
  const t1 = pts[pts.length - 1]?.time ?? 1;
  const pad = 4;
  const x = (t: number) => (t1 === t0 ? width / 2 : pad + ((t - t0) / (t1 - t0)) * (width - pad * 2));
  const y = (v: number) => height - pad - ((v - lo) / (hi - lo)) * (height - pad * 2);
  const last = pts[pts.length - 1];
  const bandTop = series.range?.high !== undefined ? y(series.range.high) : 0;
  const bandBottom = series.range?.low !== undefined ? y(series.range.low) : height;
  return (
    <svg width={width} height={height} viewBox={`0 0 ${width} ${height}`} aria-hidden className="block overflow-visible">
      {series.range ? (
        <rect data-ref-band x={0} y={bandTop} width={width} height={Math.max(0, bandBottom - bandTop)} fill="var(--ref-band)" />
      ) : null}
      {pts.length > 1 ? (
        <polyline
          points={pts.map((p) => `${x(p.time)},${y(p.value)}`).join(" ")}
          fill="none"
          stroke="var(--ink-2)"
          strokeWidth={1.5}
          strokeLinejoin="round"
          strokeLinecap="round"
        />
      ) : null}
      {last ? (
        <circle
          cx={x(last.time)}
          cy={y(last.value)}
          r={3.5}
          fill={last.verified ? pointColour(last) : "var(--surface)"}
          stroke={last.verified ? "var(--surface)" : pointColour(last)}
          strokeWidth={last.verified ? 1.5 : 1.5}
        />
      ) : null}
    </svg>
  );
}

/* ------------------------------------------------------------------ */
/* Flag glyph and delta                                                */
/* ------------------------------------------------------------------ */

/** Says where the reference range came from; a typical range is never passed off as the lab's. */
export function RangeSource({ range }: { range: LabSeries["range"] }) {
  const { m } = useI18n();
  if (!range) return <span>{m.labs.noRange}</span>;
  return (
    <span data-range-source={range.source}>{range.source === "report" ? m.labs.refReport : m.labs.refTypical}</span>
  );
}

export function FlagGlyph({ flag }: { flag: LabPoint["flag"] }) {
  const { m } = useI18n();
  if (!flag) return null;
  return (
    <span
      data-status="warning"
      className="inline-flex h-5 min-w-5 items-center justify-center rounded-[3px] border border-warning/50 bg-warning-surface px-1 font-mono text-micro font-semibold text-warning"
    >
      <span aria-hidden>{flag}</span>
      <span className="sr-only">{flag === "H" ? m.labs.high : flag === "L" ? m.labs.low : m.labs.abnormal}</span>
    </span>
  );
}

export function MovementText({ series }: { series: LabSeries }) {
  const { m, t, tag } = useI18n();
  if (series.delta === null || !series.previous) return null;
  const sign = series.delta > 0 ? "+" : series.delta < 0 ? "−" : "±";
  const delta = `${sign}${formatNumber(Math.abs(series.delta), tag)}`;
  const tone =
    series.movement === "away_from_range"
      ? "text-warning"
      : series.movement === "toward_range"
        ? "text-normal"
        : "text-ink-2";
  const words = m.labs.movement[series.movement];
  return (
    <span className={cn("text-micro", tone)}>
      {t(m.labs.since, { delta, date: formatDate(series.previous.date, tag) })}
      {words ? <span className="text-ink-3"> · {words}</span> : null}
    </span>
  );
}

/* ------------------------------------------------------------------ */
/* Tile (stat-tile contract: label, value, delta, sparkline, source)  */
/* ------------------------------------------------------------------ */

export function LabTile({
  series,
  selected,
  onSelect,
  citationFor,
}: {
  series: LabSeries;
  selected: boolean;
  onSelect: () => void;
  citationFor: (documentId: string) => Citation;
}) {
  const { m, t, tag } = useI18n();
  const { latest } = series;
  const range = formatRange(series.range, series.unit, tag);
  return (
    <div
      className={cn(
        "flex min-w-0 flex-col gap-1.5 border-line bg-surface px-3 py-2.5",
        selected && "[box-shadow:inset_0_-3px_0_var(--primary)]",
      )}
    >
      <button
        type="button"
        data-nav-item
        aria-pressed={selected}
        onClick={onSelect}
        className="flex flex-col items-start gap-1 text-left outline-offset-4"
      >
        <span className="text-label text-ink-2" lang="en">
          {series.label}
        </span>
        <span className="flex items-baseline gap-1.5">
          <span className={cn("font-mono text-[1.375rem] leading-none font-semibold", !latest.verified && "pencil")}>
            {latest.comparator ?? ""}
            {formatNumber(latest.value, tag)}
          </span>
          <span className="text-micro text-ink-3" lang="en">
            {series.unit}
          </span>
          <FlagGlyph flag={latest.flag} />
        </span>
      </button>
      <MovementText series={series} />
      <Sparkline series={series} />
      <span className="text-micro text-ink-3">
        {range ? t(m.labs.ref, { range }) : m.labs.noRange}
        {series.range?.source === "typical" ? <span className="block">{m.labs.typicalShort}</span> : null}
      </span>
      <span className="flex flex-wrap items-center gap-1.5">
        <span className="tabular text-micro text-ink-3">{formatDate(latest.date, tag)}</span>
        {!latest.verified ? <span className="text-micro text-pencil">· {m.snapshot.notVerified}</span> : null}
        <CitationChip citation={{ ...citationFor(latest.documentId), page: latest.page, bbox: latest.bbox }} quote={`${series.label} ${latest.value}`} className="max-w-full" />
      </span>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Full trend chart                                                    */
/* ------------------------------------------------------------------ */

export function LabChart({ series, height = 220 }: { series: LabSeries; height?: number }) {
  const { m, t, tag } = useI18n();
  const [ref, width] = useWidth<HTMLDivElement>();
  const [active, setActive] = useState<number | null>(null);
  const margin = { top: 16, right: 96, bottom: 28, left: 44 };
  const w = Math.max(0, width - margin.left - margin.right);
  const h = height - margin.top - margin.bottom;
  const pts = series.points;
  const [lo, hi] = yDomain(series);
  const t0 = pts[0]?.time ?? 0;
  const t1 = pts[pts.length - 1]?.time ?? 1;
  const span = t1 - t0;
  const x = (tm: number) => (span === 0 ? w / 2 : ((tm - t0) / span) * w);
  const y = (v: number) => h - ((v - lo) / (hi - lo)) * h;

  const yTicks = useMemo(() => {
    const step = niceStep((hi - lo) / 4);
    const first = Math.ceil(lo / step) * step;
    const ticks: number[] = [];
    for (let v = first; v <= hi + 1e-9; v += step) ticks.push(Number(v.toFixed(6)));
    return ticks;
  }, [lo, hi]);

  const xTicks = useMemo(() => {
    if (pts.length <= 1) return pts.map((p) => p.time);
    const count = Math.min(5, pts.length);
    return Array.from({ length: count }, (_, i) => t0 + (span * i) / (count - 1));
  }, [pts, t0, span]);

  const range = series.range;
  const bandTop = range?.high !== undefined ? y(range.high) : 0;
  const bandBottom = range?.low !== undefined ? y(range.low) : h;
  // The band's two-line label and the last value's label share the right
  // margin; move the band label clear of the value when they would overlap.
  const lastPt = pts[pts.length - 1];
  const bandMid = (bandTop + bandBottom) / 2;
  const lastY = lastPt ? y(lastPt.value) : null;
  const refLabelY =
    lastY !== null && Math.abs(lastY - bandMid) < 26
      ? Math.min(h - 14, Math.max(14, lastY + (lastY <= bandMid ? 30 : -30)))
      : bandMid;
  const rangeText = formatRange(range, series.unit, tag);
  const activePoint = active !== null ? pts[active] : null;

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowRight") setActive((a) => Math.min(pts.length - 1, (a ?? -1) + 1));
    else if (e.key === "ArrowLeft") setActive((a) => Math.max(0, (a ?? pts.length) - 1));
    else return;
    e.preventDefault();
  };

  return (
    <figure className="flex flex-col gap-2">
      <div ref={ref} className="relative w-full">
        {width > 0 ? (
          <svg
            width={width}
            height={height}
            role="img"
            aria-label={t(m.labs.chartLabel, { name: series.label, count: pts.length })}
            tabIndex={0}
            onKeyDown={onKey}
            onBlur={() => setActive(null)}
            onPointerLeave={() => setActive(null)}
            onPointerMove={(e) => {
              const rect = (e.currentTarget as SVGSVGElement).getBoundingClientRect();
              const px = e.clientX - rect.left - margin.left;
              let best = 0;
              let bestD = Infinity;
              pts.forEach((p, i) => {
                const d = Math.abs(x(p.time) - px);
                if (d < bestD) {
                  bestD = d;
                  best = i;
                }
              });
              setActive(best);
            }}
            className="block touch-pan-y outline-offset-2"
          >
            <g transform={`translate(${margin.left},${margin.top})`}>
              {yTicks.map((v) => (
                <g key={v}>
                  <line x1={0} x2={w} y1={y(v)} y2={y(v)} stroke="var(--line)" strokeWidth={1} />
                  <text x={-8} y={y(v)} dy="0.32em" textAnchor="end" className="fill-ink-3 font-mono text-[11px]">
                    {formatNumber(v, tag)}
                  </text>
                </g>
              ))}
              {range ? (
                <>
                  <rect data-ref-band x={0} y={bandTop} width={w} height={Math.max(0, bandBottom - bandTop)} fill="var(--ref-band)" />
                  <text x={w + 8} y={refLabelY} dy="-0.2em" className="fill-ink-2 text-[11px]">
                    {t(m.labs.ref, { range: "" }).trim()}
                  </text>
                  <text x={w + 8} y={refLabelY} dy="1.1em" className="fill-ink-2 font-mono text-[11px]">
                    {rangeText}
                  </text>
                </>
              ) : null}
              {xTicks.map((tm, i) => (
                <text
                  key={i}
                  x={x(tm)}
                  y={h + 18}
                  textAnchor={i === 0 && xTicks.length > 1 ? "start" : i === xTicks.length - 1 && xTicks.length > 1 ? "end" : "middle"}
                  className="fill-ink-3 text-[11px]"
                >
                  {formatMonth(tm, tag)}
                </text>
              ))}
              {pts.length > 1 ? (
                <polyline
                  points={pts.map((p) => `${x(p.time)},${y(p.value)}`).join(" ")}
                  fill="none"
                  stroke="var(--ink)"
                  strokeWidth={2}
                  strokeLinejoin="round"
                  strokeLinecap="round"
                />
              ) : null}
              {activePoint ? (
                <line x1={x(activePoint.time)} x2={x(activePoint.time)} y1={0} y2={h} stroke="var(--ink-3)" strokeWidth={1} />
              ) : null}
              {pts.map((p, i) => (
                <g key={`${p.itemId}-${i}`}>
                  <circle
                    cx={x(p.time)}
                    cy={y(p.value)}
                    r={i === active ? 6 : 5}
                    fill={p.verified ? pointColour(p) : "var(--surface)"}
                    stroke={p.verified ? "var(--surface)" : pointColour(p)}
                    strokeWidth={2}
                  />
                  {p.flag ? (
                    <text
                      x={x(p.time)}
                      y={y(p.value) - 10}
                      textAnchor="middle"
                      className="fill-warning font-mono text-[11px] font-semibold"
                    >
                      {p.flag}
                    </text>
                  ) : null}
                </g>
              ))}
              {(() => {
                const last = pts[pts.length - 1];
                if (!last || active !== null) return null;
                return (
                  <text x={x(last.time) + 10} y={y(last.value)} dy="0.32em" className="fill-ink font-mono text-[12px] font-semibold">
                    {formatNumber(last.value, tag)}
                  </text>
                );
              })()}
            </g>
          </svg>
        ) : (
          <div style={{ height }} />
        )}
        {activePoint && width > 0 ? (
          <div
            role="status"
            className="pointer-events-none absolute top-1 z-10 rounded-control border border-line bg-surface px-2.5 py-1.5 text-micro shadow-overlay"
            style={{
              left: Math.min(Math.max(0, margin.left + x(activePoint.time) - 80), Math.max(0, width - 170)),
            }}
          >
            <span className="block font-mono text-dense font-semibold text-ink">
              {formatNumber(activePoint.value, tag)} {series.unit} {activePoint.flag ? `(${activePoint.flag === "H" ? m.labs.high : activePoint.flag === "L" ? m.labs.low : m.labs.abnormal})` : ""}
            </span>
            <span className="block text-ink-2">
              {formatDate(activePoint.date, tag)}
              {!activePoint.verified ? ` · ${m.labs.pointUnverified}` : ""}
            </span>
          </div>
        ) : null}
      </div>
      <figcaption className="flex flex-wrap gap-x-4 gap-y-1 text-micro text-ink-3">
        <RangeSource range={range} />
        {pts.some((p) => !p.verified) ? (
          <span className="inline-flex items-center gap-1">
            <svg aria-hidden width="10" height="10" viewBox="0 0 10 10">
              <circle cx="5" cy="5" r="3.5" fill="var(--surface)" stroke="var(--ink)" strokeWidth="1.5" />
            </svg>
            {m.labs.pointUnverified}
          </span>
        ) : null}
      </figcaption>
    </figure>
  );
}

function niceStep(raw: number): number {
  if (!Number.isFinite(raw) || raw <= 0) return 1;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const n = raw / pow;
  const nice = n < 1.5 ? 1 : n < 3 ? 2 : n < 7 ? 5 : 10;
  return nice * pow;
}

/* ------------------------------------------------------------------ */
/* Table view                                                          */
/* ------------------------------------------------------------------ */

export function LabTable({
  series,
  citationFor,
}: {
  series: LabSeries;
  citationFor: (documentId: string) => Citation;
}) {
  const { m, tag } = useI18n();
  const rows = [...series.points].reverse();
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-dense">
        <caption className="sr-only">{series.label}</caption>
        <thead className="bg-sunken text-label text-ink-2">
          <tr>
            <th scope="col" className="h-9 px-3 text-left font-medium">{m.labs.date}</th>
            <th scope="col" className="h-9 px-3 text-right font-medium">{m.labs.value} ({series.unit})</th>
            <th scope="col" className="h-9 px-3 text-left font-medium">{m.labs.flag}</th>
            <th scope="col" className="h-9 px-3 text-left font-medium">{m.labs.source}</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((p, i) => (
            <tr key={`${p.itemId}-${i}`} className="border-b border-line last:border-b-0">
              <td className="tabular h-row px-3 whitespace-nowrap">{formatDate(p.date, tag)}</td>
              <td className={cn("tabular h-row px-3 text-right font-mono", !p.verified && "pencil")}>
                {p.comparator ?? ""}
                {formatNumber(p.value, tag)}
              </td>
              <td className="h-row px-3">
                {p.flag ? <FlagGlyph flag={p.flag} /> : <span className="text-ink-3">{m.labs.inRange}</span>}
                {!p.verified ? <span className="ml-2 text-micro text-pencil">{m.snapshot.notVerified}</span> : null}
              </td>
              <td className="h-row px-3">
                <CitationChip citation={{ ...citationFor(p.documentId), page: p.page, bbox: p.bbox }} quote={`${series.label} ${p.value}`} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
