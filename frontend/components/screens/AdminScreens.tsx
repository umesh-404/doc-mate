"use client";

import { SkeletonText } from "@/components/ui/Skeleton";
import { EmptyState, QueryErrorState } from "@/components/ui/States";
import { StatusTag } from "@/components/ui/StatusTag";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/Table";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { useAudit, useUsers } from "@/lib/queries";
import { Page, PageHeader } from "./PageHeader";

/** User directory. PENDING BACKEND: GET /admin/users. */
export function UsersScreen() {
  const { m, tag } = useI18n();
  const users = useUsers();
  return (
    <Page>
      <PageHeader meta={m.admin.title} title={m.admin.users} />
      {users.isPending ? <SkeletonText lines={5} /> : null}
      {users.error ? <QueryErrorState error={users.error} onRetry={() => void users.refetch()} feature="GET /admin/users" /> : null}
      {users.data ? (
        <div className="overflow-x-auto rounded-card border border-line bg-surface">
          <Table caption={m.admin.users}>
            <THead>
              <TR>
                <TH>{m.admin.colName}</TH>
                <TH className="max-md:hidden">{m.admin.colEmail}</TH>
                <TH>{m.admin.colRole}</TH>
                <TH>{m.admin.colStatus}</TH>
                <TH className="max-sm:hidden">{m.admin.colMfa}</TH>
                <TH className="max-lg:hidden">{m.admin.colLastActive}</TH>
              </TR>
            </THead>
            <TBody>
              {users.data.map((u) => (
                <TR key={u.id}>
                  <TD className="font-medium">{u.full_name ?? u.email}</TD>
                  <TD className="max-md:hidden" lang="en">{u.email}</TD>
                  <TD>{m.roles[u.role]}</TD>
                  <TD>
                    <StatusTag size="sm" tone={u.is_active ? "neutral" : "warning"} icon="none">
                      {u.is_active ? m.admin.active : m.admin.inactive}
                    </StatusTag>
                  </TD>
                  <TD className="max-sm:hidden">{u.mfa_enabled ? m.admin.mfaOn : m.admin.mfaOff}</TD>
                  <TD className="tabular text-ink-2 max-lg:hidden">{u.last_login_at ? formatDateTime(u.last_login_at, tag) : m.common.notAvailable}</TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </div>
      ) : null}
    </Page>
  );
}

/** Access log (live: GET /audit/recent). Shows who, what and when; no clinical content. */
export function AuditScreen() {
  const { m, tag } = useI18n();
  const audit = useAudit();
  const entries = audit.data?.entries ?? [];
  return (
    <Page wide>
      <PageHeader meta={m.admin.title} title={m.admin.audit} />
      {audit.isPending ? <SkeletonText lines={8} /> : null}
      {audit.error ? <QueryErrorState error={audit.error} onRetry={() => void audit.refetch()} feature="GET /audit/recent" /> : null}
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
