"use client";

import { Menu } from "@base-ui/react/menu";
import { useQueryClient } from "@tanstack/react-query";
import { ChevronDown, Copy, UserPlus } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Dialog } from "@/components/ui/Dialog";
import { Field, Input } from "@/components/ui/Field";
import { Segmented } from "@/components/ui/Segmented";
import { SkeletonText } from "@/components/ui/Skeleton";
import { QueryErrorState } from "@/components/ui/States";
import { StatusTag } from "@/components/ui/StatusTag";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/Table";
import { useToast } from "@/components/ui/Toast";
import * as adminApi from "@/lib/api/admin";
import type { AdminUser, WithTemporaryPassword } from "@/lib/api/admin";
import { ApiError } from "@/lib/api/client";
import type { Role } from "@/lib/api/types";
import { formatDateTime, toDate } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { qk, useUsers } from "@/lib/queries";
import { useSession } from "@/lib/session";
import { AssignmentsSheet } from "./AdminAssignments";
import { Page, PageHeader } from "./PageHeader";

const ROLES: Role[] = ["reception", "doctor", "admin"];

function isLocked(u: AdminUser): boolean {
  const until = toDate(u.locked_until);
  return Boolean(until && until.getTime() > Date.now());
}

type Pending =
  | { kind: "deactivate" | "reactivate" | "unlock" | "reset-mfa" | "reset-password"; user: AdminUser }
  | { kind: "role"; user: AdminUser };

export function UsersScreen() {
  const { m, tag } = useI18n();
  const users = useUsers();
  const { user: me } = useSession();
  const qc = useQueryClient();
  const { notify } = useToast();
  const [creating, setCreating] = useState(false);
  const [pending, setPending] = useState<Pending | null>(null);
  const [busy, setBusy] = useState(false);
  const [secret, setSecret] = useState<{ title: string; result: WithTemporaryPassword } | null>(null);
  const [assignFor, setAssignFor] = useState<AdminUser | null>(null);

  const errorFor = (err: unknown) => {
    const code = err instanceof ApiError ? err.code : "";
    return (m.adminUsers.errors as Record<string, string>)[code] ?? `${m.adminUsers.errors.generic}${err instanceof ApiError ? ` (${err.status} ${err.code})` : ""}`;
  };

  const run = async (p: Pending, role?: Role) => {
    setBusy(true);
    try {
      if (p.kind === "reset-password") {
        const r = await adminApi.resetPassword(p.user.id);
        setSecret({ title: m.adminUsers.resetDone, result: r });
      } else if (p.kind === "role") {
        if (role) await adminApi.changeRole(p.user.id, role);
        notify(m.adminUsers.roleChanged);
      } else {
        await adminApi.userAction(p.user.id, p.kind);
        notify(m.adminUsers.done[p.kind]);
      }
      setPending(null);
      await qc.invalidateQueries({ queryKey: qk.users });
    } catch (err) {
      notify(errorFor(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Page wide>
      <PageHeader
        meta={m.admin.title}
        title={m.admin.users}
        description={m.adminUsers.intro}
        actions={
          <Button variant="primary" onClick={() => setCreating(true)}>
            <UserPlus aria-hidden />
            {m.adminUsers.create}
          </Button>
        }
      />
      {users.isPending ? <SkeletonText lines={5} /> : null}
      {users.error ? <QueryErrorState error={users.error} onRetry={() => void users.refetch()} /> : null}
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
                <TH className="text-right">
                  <span className="sr-only">{m.queue.actions}</span>
                </TH>
              </TR>
            </THead>
            <TBody>
              {users.data.map((u) => {
                const locked = isLocked(u);
                const self = u.id === me.id;
                return (
                  <TR key={u.id} data-testid="user-row" className={u.is_active ? undefined : "text-ink-3"}>
                    <TD className="font-medium">
                      {u.full_name ?? u.email}
                      {self ? <span className="ml-1.5 text-micro font-normal text-ink-3">{m.adminUsers.you}</span> : null}
                    </TD>
                    <TD className="max-md:hidden" lang="en">
                      {u.email}
                    </TD>
                    <TD>{m.roles[u.role]}</TD>
                    <TD>
                      <span className="flex flex-wrap gap-1">
                        <StatusTag size="sm" tone={u.is_active ? "neutral" : "warning"} icon="none">
                          {u.is_active ? m.admin.active : m.admin.inactive}
                        </StatusTag>
                        {locked ? (
                          <StatusTag size="sm" tone="warning">
                            {m.adminUsers.locked}
                          </StatusTag>
                        ) : null}
                        {u.must_change_password ? (
                          <StatusTag size="sm" tone="pencil" icon="none">
                            {m.adminUsers.mustChange}
                          </StatusTag>
                        ) : null}
                      </span>
                    </TD>
                    <TD className="max-sm:hidden">{u.mfa_enabled ? m.admin.mfaOn : m.admin.mfaOff}</TD>
                    <TD className="tabular text-ink-2 max-lg:hidden">
                      {u.last_login_at ? formatDateTime(u.last_login_at, tag) : m.adminUsers.never}
                    </TD>
                    <TD className="text-right">
                      <Menu.Root>
                        <Menu.Trigger
                          aria-label={`${m.adminUsers.manage}: ${u.full_name ?? u.email}`}
                          className="inline-flex h-8 items-center gap-1 rounded-control border border-control px-2.5 text-dense text-ink hover:bg-sunken data-popup-open:bg-sunken pointer-coarse:h-control"
                        >
                          {m.adminUsers.manage}
                          <ChevronDown aria-hidden className="size-4" />
                        </Menu.Trigger>
                        <Menu.Portal>
                          <Menu.Positioner sideOffset={4} align="end" className="z-50">
                            <Menu.Popup className="min-w-56 rounded-control border border-line bg-surface py-1 shadow-overlay outline-none">
                              {[
                                { key: "assign", label: m.adminUsers.assignments, show: true, danger: false },
                                { key: "role", label: m.adminUsers.changeRole, show: !self && u.is_active, danger: false },
                                { key: "reset-password", label: m.adminUsers.resetPassword, show: u.is_active, danger: false },
                                { key: "unlock", label: m.adminUsers.unlock, show: locked, danger: false },
                                { key: "reset-mfa", label: m.adminUsers.resetMfa, show: u.mfa_enabled, danger: false },
                                { key: "reactivate", label: m.adminUsers.reactivate, show: !u.is_active, danger: false },
                                { key: "deactivate", label: m.adminUsers.deactivate, show: u.is_active && !self, danger: true },
                              ]
                                .filter((a) => a.show)
                                .map((a) => (
                                  <Menu.Item
                                    key={a.key}
                                    onClick={() =>
                                      a.key === "assign" ? setAssignFor(u) : setPending({ kind: a.key as Pending["kind"], user: u } as Pending)
                                    }
                                    className={`flex min-h-target cursor-default items-center px-3 py-2 text-dense outline-none data-highlighted:bg-primary-wash ${a.danger ? "text-critical" : "text-ink"}`}
                                  >
                                    {a.label}
                                  </Menu.Item>
                                ))}
                            </Menu.Popup>
                          </Menu.Positioner>
                        </Menu.Portal>
                      </Menu.Root>
                    </TD>
                  </TR>
                );
              })}
            </TBody>
          </Table>
        </div>
      ) : null}

      <CreateUserDialog
        open={creating}
        onOpenChange={setCreating}
        onCreated={(r) => {
          setCreating(false);
          setSecret({ title: m.adminUsers.createdTitle, result: r });
          void qc.invalidateQueries({ queryKey: qk.users });
        }}
        errorFor={errorFor}
      />
      {pending && pending.kind !== "role" ? (
        <ConfirmDialog
          open
          onOpenChange={(o) => !o && setPending(null)}
          title={m.adminUsers.confirm[pending.kind].title}
          body={m.adminUsers.confirm[pending.kind].body.replace("{name}", pending.user.full_name ?? pending.user.email)}
          confirmLabel={m.adminUsers.confirm[pending.kind].action}
          destructive={pending.kind === "deactivate" || pending.kind === "reset-mfa" || pending.kind === "reset-password"}
          busy={busy}
          onConfirm={() => void run(pending)}
        />
      ) : null}
      {pending?.kind === "role" ? (
        <RoleDialog user={pending.user} busy={busy} onClose={() => setPending(null)} onSave={(role) => void run(pending, role)} />
      ) : null}
      {secret ? <SecretDialog title={secret.title} result={secret.result} onClose={() => setSecret(null)} /> : null}
      <AssignmentsSheet user={assignFor} onOpenChange={(o) => !o && setAssignFor(null)} />
    </Page>
  );
}

function CreateUserDialog({
  open,
  onOpenChange,
  onCreated,
  errorFor,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onCreated: (r: WithTemporaryPassword) => void;
  errorFor: (err: unknown) => string;
}) {
  const { m } = useI18n();
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title={m.adminUsers.create} description={m.adminUsers.createHint} size="sm">
      {open ? <CreateUserForm onCancel={() => onOpenChange(false)} onCreated={onCreated} errorFor={errorFor} /> : null}
    </Dialog>
  );
}

function CreateUserForm({
  onCancel,
  onCreated,
  errorFor,
}: {
  onCancel: () => void;
  onCreated: (r: WithTemporaryPassword) => void;
  errorFor: (err: unknown) => string;
}) {
  const { m } = useI18n();
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role | null>(null);
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const emailOk = /^[^\s@]+@[^\s@]+$/.test(email.trim());
  return (
    <form
      noValidate
      className="flex flex-col gap-4"
      onSubmit={async (e) => {
        e.preventDefault();
        setTried(true);
        if (!name.trim() || !emailOk || !role) return;
        setBusy(true);
        setError(null);
        try {
          onCreated(await adminApi.createUser({ full_name: name.trim(), email: email.trim(), role }));
        } catch (err) {
          setError(errorFor(err));
        } finally {
          setBusy(false);
        }
      }}
    >
      {error ? (
        <p role="alert" className="rounded-control border border-warning/40 bg-warning-surface px-3 py-2 text-dense">
          {error}
        </p>
      ) : null}
      <Field label={m.adminUsers.fullName} error={tried && !name.trim() ? m.common.required : null} required>
        <Input value={name} onChange={(e) => setName(e.target.value)} autoComplete="off" maxLength={255} />
      </Field>
      <Field label={m.adminUsers.email} hint={m.adminUsers.emailHint} error={tried && !emailOk ? m.adminUsers.emailError : null} required>
        <Input value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="off" lang="en" inputMode="email" maxLength={255} />
      </Field>
      <Field label={m.admin.colRole} error={tried && !role ? m.common.required : null} required>
        <Segmented<Role> value={role} onValueChange={setRole} options={ROLES.map((r) => ({ value: r, label: m.roles[r] }))} />
      </Field>
      <div className="flex justify-end gap-2 border-t border-line pt-4">
        <Button onClick={onCancel}>{m.common.cancel}</Button>
        <Button type="submit" variant="primary" busy={busy}>
          {m.adminUsers.createSubmit}
        </Button>
      </div>
    </form>
  );
}

function RoleDialog({
  user,
  busy,
  onClose,
  onSave,
}: {
  user: AdminUser;
  busy: boolean;
  onClose: () => void;
  onSave: (role: Role) => void;
}) {
  const { m, t } = useI18n();
  const [role, setRole] = useState<Role>(user.role);
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title={m.adminUsers.changeRole} description={t(m.adminUsers.roleHint, { name: user.full_name ?? user.email })} size="sm">
      <div className="flex flex-col gap-4">
        <Field label={m.admin.colRole}>
          <Segmented<Role> value={role} onValueChange={setRole} options={ROLES.map((r) => ({ value: r, label: m.roles[r] }))} />
        </Field>
        <div className="flex justify-end gap-2">
          <Button onClick={onClose}>{m.common.cancel}</Button>
          <Button variant="primary" busy={busy} disabled={role === user.role} onClick={() => onSave(role)}>
            {m.common.save}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}

/** The one place a temporary password is shown. It is never stored. */
function SecretDialog({ title, result, onClose }: { title: string; result: WithTemporaryPassword; onClose: () => void }) {
  const { m, t } = useI18n();
  const [copied, setCopied] = useState(false);
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()} title={title} description={t(m.adminUsers.secretFor, { name: result.user.full_name ?? result.user.email })} size="sm">
      <div className="flex flex-col gap-4">
        <div className="flex items-center gap-2 rounded-control border border-line bg-sunken px-3 py-2">
          <code className="flex-1 font-mono text-data break-all select-all" data-testid="temporary-password">
            {result.temporary_password}
          </code>
          <Button
            size="sm"
            variant="quiet"
            onClick={async () => {
              try {
                await navigator.clipboard.writeText(result.temporary_password);
                setCopied(true);
              } catch {
                /* clipboard blocked: the text is selectable */
              }
            }}
          >
            <Copy aria-hidden />
            {copied ? m.adminUsers.copied : m.adminUsers.copy}
          </Button>
        </div>
        <p className="text-dense text-ink-2">{m.adminUsers.secretBody}</p>
        <div className="flex justify-end">
          <Button variant="primary" onClick={onClose}>
            {m.adminUsers.secretDone}
          </Button>
        </div>
      </div>
    </Dialog>
  );
}
