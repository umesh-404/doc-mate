"use client";

import { ShieldCheck } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { SkeletonText } from "@/components/ui/Skeleton";
import { EmptyState, QueryErrorState } from "@/components/ui/States";
import { StatusTag } from "@/components/ui/StatusTag";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/Table";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { useAudit, useAuditVerify } from "@/lib/queries";
import { Page, PageHeader } from "./PageHeader";

export { UsersScreen } from "./AdminUsers";

/** Access log (live: GET /audit/recent). Shows who, what and when; no clinical content. */
export function AuditScreen() {
  const { m, tag } = useI18n();
  const audit = useAudit();
  const entries = audit.data?.entries ?? [];
  return (
    <Page wide>
      <PageHeader meta={m.admin.title} title={m.admin.audit} description={m.auditVerify.intro} />
      <ChainCheck />
      {audit.isPending ? <SkeletonText lines={8} /> : null}
      {audit.error ? <QueryErrorState error={audit.error} onRetry={() => void audit.refetch()} /> : null}
      {audit.data && entries.length === 0 ? <EmptyState title={m.admin.auditEmpty} /> : null}
      {entries.length > 0 ? (
        <div className="overflow-x-auto rounded-card border border-line bg-surface">
          <Table caption={m.admin.audit}>
            <THead>
              <TR>
                <TH>{m.admin.auditAt}</TH>
                <TH>{m.admin.auditActor}</TH>
                <TH>{m.admin.auditAction}</TH>
                <TH className="max-md:hidden">{m.admin.auditResource}</TH>
              </TR>
            </THead>
            <TBody>
              {entries.map((e) => {
                const label = (m.admin.actions as Record<string, string>)[e.action] ?? e.action;
                return (
                  <TR key={e.id} className={e.break_glass ? "bg-warning-surface" : undefined}>
                    <TD className="tabular whitespace-nowrap text-ink-2">{formatDateTime(e.at, tag)}</TD>
                    <TD>
                      {e.actor_name ?? m.common.unknown}
                      {e.actor_role ? (
                        <span className="ml-1.5 text-micro text-ink-3">
                          {(m.roles as Record<string, string>)[e.actor_role] ?? e.actor_role}
                        </span>
                      ) : null}
                    </TD>
                    <TD>
                      <span className="flex flex-wrap items-center gap-2">
                        {label}
                        {e.break_glass ? <StatusTag size="sm" tone="warning">{m.admin.auditBreakGlass}</StatusTag> : null}
                      </span>
                    </TD>
                    <TD className="font-mono text-micro text-ink-3 max-md:hidden">
                      {e.resource_type ? `${e.resource_type} ` : ""}
                      {e.resource_id?.slice(0, 8)}
                    </TD>
                  </TR>
                );
              })}
            </TBody>
          </Table>
        </div>
      ) : null}
    </Page>
  );
}

/**
 * Recompute the audit hash chain on request. A broken chain names the first
 * bad row; that is a security incident, not a display glitch.
 */
function ChainCheck() {
  const { m, t, tag } = useI18n();
  const check = useAuditVerify();
  const r = check.data;
  return (
    <section
      aria-labelledby="chain-h"
      className="flex flex-wrap items-center gap-x-4 gap-y-2 rounded-card border border-line bg-surface px-4 py-3"
      data-testid="audit-verify"
    >
      <h2 id="chain-h" className="text-h3">
        {m.auditVerify.title}
      </h2>
      <div className="min-w-0 flex-1 text-dense" role="status">
        {check.isFetching ? m.auditVerify.running : null}
        {!check.isFetching && r?.ok ? (
          <StatusTag tone="normal">{t(m.auditVerify.ok, { checked: r.checked.toLocaleString(tag), total: r.total_rows.toLocaleString(tag) })}</StatusTag>
        ) : null}
        {!check.isFetching && r && !r.ok ? (
          <StatusTag tone="critical">
            {t(m.auditVerify.broken, { seq: String(r.first_bad_seq ?? "?"), problem: r.problem ?? "" })}
          </StatusTag>
        ) : null}
        {!check.isFetching && check.error ? <span className="text-critical">{m.auditVerify.failed}</span> : null}
        {!r && !check.isFetching && !check.error ? <span className="text-ink-2">{m.auditVerify.notRun}</span> : null}
      </div>
      <Button size="sm" onClick={() => void check.refetch()} busy={check.isFetching}>
        <ShieldCheck aria-hidden />
        {m.auditVerify.run}
      </Button>
    </section>
  );
}
