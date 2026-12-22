"use client";

import { ChevronLeft, ChevronRight, Plus, Search } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { sexLabel } from "@/components/clinical/IdentityBar";
import { Button, ButtonLink } from "@/components/ui/Button";
import { Kbd } from "@/components/ui/Kbd";
import { SkeletonText } from "@/components/ui/Skeleton";
import { EmptyState, QueryErrorState } from "@/components/ui/States";
import { StatusTag } from "@/components/ui/StatusTag";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/Table";
import { PATIENT_PAGE_SIZE } from "@/lib/api/patients";
import { ageFromDob, formatDate } from "@/lib/format";
import { nativeLabels, isLocale } from "@/lib/i18n/config";
import { useI18n } from "@/lib/i18n/client";
import { useOffline } from "@/lib/offline/provider";
import { usePatients } from "@/lib/queries";
import { moveFocus, useShortcuts } from "@/lib/shortcuts";
import { Page, PageHeader } from "./PageHeader";
import { useDebounced } from "./Visits";

/**
 * Patient register with server-side search (`GET /patients?q=`): a name
 * substring, or an exact UHID, phone or ABHA number, within the user's
 * facilities. The total comes from `X-Total-Count`. j/k move between rows.
 */
export function PatientList({ basePath, canCreate }: { basePath: string; canCreate: boolean }) {
  const { m, t, tag } = useI18n();
  const router = useRouter();
  const params = useSearchParams();
  const page = Math.max(0, Number(params.get("page") ?? "1") - 1) || 0;
  const urlQuery = params.get("q") ?? "";
  const [query, setQuery] = useState(urlQuery);
  const debounced = useDebounced(query, 350);
  const list = usePatients(page, urlQuery);
  const { online } = useOffline();
  useEffect(() => {
    if (debounced.trim() === urlQuery.trim()) return;
    const next = new URLSearchParams();
    if (debounced.trim()) next.set("q", debounced.trim());
    router.replace(`${basePath}${next.size ? `?${next.toString()}` : ""}`);
  }, [debounced, urlQuery, basePath, router]);
  const tableRef = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);

  useShortcuts({
    j: () => moveFocus(tableRef.current, 1),
    k: () => moveFocus(tableRef.current, -1),
    "/": () => searchRef.current?.focus(),
    ...(canCreate ? { n: () => router.push("/reception/patients/new") } : {}),
  });

  const rows = list.data?.rows ?? [];
  const go = (p: number) => {
    const next = new URLSearchParams();
    if (urlQuery) next.set("q", urlQuery);
    next.set("page", String(p + 1));
    router.push(`${basePath}?${next.toString()}`);
  };
  const total = list.data?.total ?? null;
  const from = page * PATIENT_PAGE_SIZE + 1;
  const to = page * PATIENT_PAGE_SIZE + rows.length;

  return (
    <Page>
      <PageHeader
        title={m.patients.title}
        actions={
          canCreate ? (
            <ButtonLink href="/reception/patients/new" variant="primary">
              <Plus aria-hidden />
              {m.header.navNewPatient}
            </ButtonLink>
          ) : null
        }
      />
      <div className="flex flex-wrap items-end justify-between gap-3">
        <label className="flex w-full max-w-sm flex-col gap-1.5">
          <span className="text-label font-medium">{m.patients.searchLabel}</span>
          <span className="relative">
            <Search aria-hidden className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-3" />
            <input
              ref={searchRef}
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={m.patients.searchHint}
              className="h-control w-full rounded-control border border-control bg-surface pr-3 pl-9 text-body placeholder:text-ink-3"
            />
          </span>
        </label>
        {!online && list.data ? <StatusTag tone="offline">{m.sync.offline}</StatusTag> : null}
      </div>

      {list.isPending ? <SkeletonText lines={8} /> : null}
      {list.error ? <QueryErrorState error={list.error} onRetry={() => void list.refetch()} /> : null}
      {list.data && list.data.rows.length === 0 && page === 0 && !urlQuery ? (
        <EmptyState
          title={m.patients.emptyTitle}
          body={canCreate ? m.patients.emptyBody : undefined}
        />
      ) : null}
      {list.data && urlQuery && rows.length === 0 ? (
        <EmptyState
          title={t(m.patients.noMatch, { query: urlQuery })}
          body={canCreate ? m.patients.noMatchBody : undefined}
          action={
            canCreate ? (
              <ButtonLink href={`/reception/patients/new?name=${encodeURIComponent(urlQuery)}`} size="sm">
                <Plus aria-hidden />
                {m.header.navNewPatient}
              </ButtonLink>
            ) : undefined
          }
        />
      ) : null}
      {list.data && list.data.rows.length > 0 ? (
        <>
          <div ref={tableRef} className="overflow-x-auto rounded-card border border-line bg-surface @container">
            <Table caption={m.patients.title}>
              <THead>
                <TR>
                  <TH>{m.patients.colName}</TH>
                  <TH>{m.patients.colAgeSex}</TH>
                  <TH className="max-md:hidden">{m.patients.colIds}</TH>
                  <TH className="max-lg:hidden">{m.patients.colLanguage}</TH>
                  <TH className="max-sm:hidden">{m.patients.colRegistered}</TH>
                </TR>
              </THead>
              <TBody>
                {rows.map((p) => {
                  const age = p.age ?? ageFromDob(p.date_of_birth ?? null);
                  const sex = sexLabel(p.sex ?? p.gender, m);
                  return (
                    <TR key={p.id} className="hover:bg-sunken/60 focus-within:bg-primary-wash/50">
                      <TD className="min-w-[12rem]">
                        <Link
                          href={`${basePath}/${p.id}`}
                          data-nav-item
                          className="font-medium text-ink underline-offset-2 hover:underline"
                        >
                          {p.full_name}
                        </Link>
                        {p.phone ? <span className="block font-mono text-micro text-ink-3 md:hidden">{p.phone}</span> : null}
                      </TD>
                      <TD className="tabular whitespace-nowrap">
                        {[age !== null && age !== undefined ? t(m.common.yearsShort, { age }) : null, sex].filter(Boolean).join(" · ") ||
                          m.common.notAvailable}
                      </TD>
                      <TD className="font-mono text-micro text-ink-2 max-md:hidden">
                        {p.uhid ? (
                          <span className="block">
                            {m.patients.uhid} {p.uhid}
                          </span>
                        ) : null}
                        {p.abha_id ? (
                          <span className="block">
                            {m.patients.abha} {p.abha_id}
                          </span>
                        ) : null}
                      </TD>
                      <TD className="max-lg:hidden" lang={p.preferred_language}>
                        {isLocale(p.preferred_language) ? nativeLabels[p.preferred_language] : p.preferred_language}
                      </TD>
                      <TD className="tabular whitespace-nowrap text-ink-2 max-sm:hidden">{formatDate(p.created_at, tag)}</TD>
                    </TR>
                  );
                })}
              </TBody>
            </Table>
          </div>
          <nav aria-label={m.patients.title} className="flex items-center justify-between gap-3">
            <Button size="sm" onClick={() => go(page - 1)} disabled={page === 0}>
              <ChevronLeft aria-hidden />
              {m.common.previous}
            </Button>
            <span className="tabular text-label text-ink-2" aria-live="polite">
              {total !== null
                ? t(m.patients.rangeStatus, { from, to, total })
                : t(m.patients.pageStatus, { page: page + 1 })}
            </span>
            <Button size="sm" onClick={() => go(page + 1)} disabled={!list.data.hasNext}>
              {m.common.next}
              <ChevronRight aria-hidden />
            </Button>
          </nav>
          <p className="text-micro text-ink-3 max-sm:hidden">
            <Kbd>j</Kbd> <Kbd>k</Kbd> {m.shortcuts.next.toLowerCase()} / {m.shortcuts.prev.toLowerCase()} · <Kbd>/</Kbd> {m.shortcuts.search.toLowerCase()}
          </p>
        </>
      ) : null}
    </Page>
  );
}
