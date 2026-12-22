"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, MonitorPlay, Plus } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Checkbox } from "@/components/ui/Checkbox";
import { Dialog } from "@/components/ui/Dialog";
import { Field, Input } from "@/components/ui/Field";
import { QrCode } from "@/components/ui/QrCode";
import { SkeletonText } from "@/components/ui/Skeleton";
import { EmptyState, QueryErrorState } from "@/components/ui/States";
import { StatusTag } from "@/components/ui/StatusTag";
import { Table, TBody, TD, TH, THead, TR } from "@/components/ui/Table";
import { useToast } from "@/components/ui/Toast";
import { createDisplayToken, listDisplayTokens, revokeDisplayToken, type DisplayTokenCreated } from "@/lib/api/admin";
import { ApiError } from "@/lib/api/client";
import { createDepartment, createFacility, updateDepartment, type Department, type Facility } from "@/lib/api/platform";
import { formatDateTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { useDepartments, useFacilities } from "@/lib/queries";
import { cn } from "@/lib/utils";
import { Page, PageHeader } from "./PageHeader";

function apiMessage(err: unknown, m: ReturnType<typeof useI18n>["m"]): string {
  const code = err instanceof ApiError ? err.code : "";
  return (m.facilities.errors as Record<string, string>)[code] ?? `${m.facilities.errors.generic}${err instanceof ApiError ? ` (${err.status} ${err.code})` : ""}`;
}

export function FacilitiesScreen() {
  const { m } = useI18n();
  const facilities = useFacilities();
  const [selected, setSelected] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const list = facilities.data ?? [];
  const current = list.find((f) => f.id === selected) ?? list[0] ?? null;
  return (
    <Page wide>
      <PageHeader
        meta={m.admin.title}
        title={m.facilities.title}
        description={m.facilities.intro}
        actions={
          <Button onClick={() => setCreating(true)}>
            <Plus aria-hidden />
            {m.facilities.add}
          </Button>
        }
      />
      {facilities.isPending ? <SkeletonText lines={5} /> : null}
      {facilities.error ? <QueryErrorState error={facilities.error} onRetry={() => void facilities.refetch()} /> : null}
      {facilities.data && list.length === 0 ? <EmptyState title={m.facilities.empty} /> : null}
      {current ? (
        <div className="grid gap-6 lg:grid-cols-[18rem_minmax(0,1fr)]">
          <nav aria-label={m.facilities.title} className="self-start">
            <ul className="divide-y divide-line rounded-card border border-line bg-surface">
              {list.map((f) => (
                <li key={f.id}>
                  <button
                    type="button"
                    aria-current={f.id === current.id ? "true" : undefined}
                    onClick={() => setSelected(f.id)}
                    className={cn(
                      "flex w-full items-start gap-2 px-3 py-2.5 text-left hover:bg-sunken",
                      f.id === current.id && "bg-primary-wash [box-shadow:inset_3px_0_0_var(--primary)]",
                    )}
                  >
                    <Building2 aria-hidden className="mt-0.5 size-4 shrink-0 text-ink-3" />
                    <span className="min-w-0 flex-1">
                      <span className="block text-dense font-medium">{f.name}</span>
                      <span className="block font-mono text-micro text-ink-3">
                        {f.code}
                        {f.district ? ` · ${f.district}` : ""}
                      </span>
                    </span>
                    {!f.is_active ? <StatusTag size="sm" tone="neutral" icon="none">{m.admin.inactive}</StatusTag> : null}
                  </button>
                </li>
              ))}
            </ul>
          </nav>
          <FacilityDetail key={current.id} facility={current} />
        </div>
      ) : null}
      <CreateFacilityDialog open={creating} onOpenChange={setCreating} onCreated={(f) => setSelected(f.id)} />
    </Page>
  );
}

function FacilityDetail({ facility }: { facility: Facility }) {
  const { m } = useI18n();
  const departments = useDepartments(facility.id, true);
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<Department | null>(null);
  const [display, setDisplay] = useState<Department | null>(null);
  return (
    <section aria-labelledby="fac-h" className="flex min-w-0 flex-col gap-4">
      <div className="flex flex-wrap items-baseline justify-between gap-3">
        <div>
          <h2 id="fac-h" className="text-h2">
            {facility.name}
          </h2>
          <p className="text-micro text-ink-3">
            {[facility.code, facility.hfr_id ? `HFR ${facility.hfr_id}` : null, facility.district, facility.state, facility.timezone]
              .filter(Boolean)
              .join(" · ")}
          </p>
        </div>
        <Button size="sm" onClick={() => setAdding(true)}>
          <Plus aria-hidden />
          {m.facilities.addDepartment}
        </Button>
      </div>
      {departments.isPending ? <SkeletonText lines={3} /> : null}
      {departments.error ? <QueryErrorState error={departments.error} /> : null}
      {departments.data && departments.data.length === 0 ? <EmptyState title={m.facilities.noDepartments} /> : null}
      {departments.data && departments.data.length > 0 ? (
        <div className="overflow-x-auto rounded-card border border-line bg-surface">
          <Table caption={m.facilities.departments}>
            <THead>
              <TR>
                <TH>{m.facilities.department}</TH>
                <TH>{m.facilities.code}</TH>
                <TH>{m.facilities.prefix}</TH>
                <TH>{m.admin.colStatus}</TH>
                <TH className="text-right">
                  <span className="sr-only">{m.queue.actions}</span>
                </TH>
              </TR>
            </THead>
            <TBody>
              {departments.data.map((d) => (
                <TR key={d.id} className={d.is_active ? undefined : "text-ink-3"}>
                  <TD className="font-medium">{d.name}</TD>
                  <TD className="font-mono">{d.code}</TD>
                  <TD className="font-mono">{d.token_prefix ?? d.code}</TD>
                  <TD>
                    <StatusTag size="sm" tone="neutral" icon="none">
                      {d.is_active ? m.admin.active : m.admin.inactive}
                    </StatusTag>
                  </TD>
                  <TD className="text-right whitespace-nowrap">
                    <Button size="sm" variant="quiet" onClick={() => setEditing(d)}>
                      {m.common.edit}
                    </Button>
                    {d.is_active ? (
                      <Button size="sm" variant="quiet" onClick={() => setDisplay(d)}>
                        <MonitorPlay aria-hidden />
                        {m.displayTokens.open}
                      </Button>
                    ) : null}
                  </TD>
                </TR>
              ))}
            </TBody>
          </Table>
        </div>
      ) : null}
      <DepartmentDialog facility={facility} department={editing} open={adding || editing !== null} onClose={() => { setAdding(false); setEditing(null); }} />
      <DisplayTokenDialog department={display} onClose={() => setDisplay(null)} />
    </section>
  );
}

function CreateFacilityDialog({
  open,
  onOpenChange,
  onCreated,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  onCreated: (f: Facility) => void;
}) {
  const { m } = useI18n();
  const qc = useQueryClient();
  const [v, setV] = useState({ name: "", code: "", hfr_id: "", state: "", district: "", timezone: "Asia/Kolkata" });
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const codeOk = /^[A-Za-z0-9_-]{2,32}$/.test(v.code);
  const set = (k: keyof typeof v) => (e: React.ChangeEvent<HTMLInputElement>) => setV((s) => ({ ...s, [k]: e.target.value }));
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title={m.facilities.add} size="md">
      <form
        noValidate
        className="flex flex-col gap-4"
        onSubmit={async (e) => {
          e.preventDefault();
          setTried(true);
          if (v.name.trim().length < 2 || !codeOk) return;
          setBusy(true);
          setError(null);
          try {
            const f = await createFacility({
              name: v.name.trim(),
              code: v.code.trim(),
              hfr_id: v.hfr_id.trim() || null,
              state: v.state.trim() || null,
              district: v.district.trim() || null,
              timezone: v.timezone.trim() || "Asia/Kolkata",
            });
            await qc.invalidateQueries({ queryKey: ["facilities"] });
            onCreated(f);
            onOpenChange(false);
          } catch (err) {
            setError(apiMessage(err, m));
          } finally {
            setBusy(false);
          }
        }}
      >
        {error ? <p role="alert" className="rounded-control border border-warning/40 bg-warning-surface px-3 py-2 text-dense">{error}</p> : null}
        <Field label={m.facilities.name} error={tried && v.name.trim().length < 2 ? m.common.required : null} required>
          <Input value={v.name} onChange={set("name")} maxLength={255} />
        </Field>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={m.facilities.code} hint={m.facilities.codeHint} error={tried && !codeOk ? m.facilities.codeError : null} required>
            <Input value={v.code} onChange={set("code")} className="font-mono uppercase" maxLength={32} />
          </Field>
          <Field label={m.facilities.hfr} hint={m.facilities.hfrHint}>
            <Input value={v.hfr_id} onChange={set("hfr_id")} className="font-mono" maxLength={64} />
          </Field>
          <Field label={m.facilities.state}>
            <Input value={v.state} onChange={set("state")} maxLength={64} />
          </Field>
          <Field label={m.facilities.district}>
            <Input value={v.district} onChange={set("district")} maxLength={64} />
          </Field>
        </div>
        <Field label={m.facilities.timezone} hint={m.facilities.timezoneHint}>
          <Input value={v.timezone} onChange={set("timezone")} className="font-mono" lang="en" maxLength={64} />
        </Field>
        <div className="flex justify-end gap-2 border-t border-line pt-4">
          <Button onClick={() => onOpenChange(false)}>{m.common.cancel}</Button>
          <Button type="submit" variant="primary" busy={busy}>
            {m.common.save}
          </Button>
        </div>
      </form>
    </Dialog>
  );
}

function DepartmentDialog({
  facility,
  department,
  open,
  onClose,
}: {
  facility: Facility;
  department: Department | null;
  open: boolean;
  onClose: () => void;
}) {
  const { m } = useI18n();
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()} title={department ? m.facilities.editDepartment : m.facilities.addDepartment} description={facility.name} size="sm">
      {open ? <DepartmentForm key={department?.id ?? "new"} facility={facility} department={department} onClose={onClose} /> : null}
    </Dialog>
  );
}

function DepartmentForm({ facility, department, onClose }: { facility: Facility; department: Department | null; onClose: () => void }) {
  const { m } = useI18n();
  const qc = useQueryClient();
  const [name, setName] = useState(department?.name ?? "");
  const [code, setCode] = useState(department?.code ?? "");
  const [prefix, setPrefix] = useState(department?.token_prefix ?? "");
  const [active, setActive] = useState(department?.is_active ?? true);
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const codeOk = department ? true : /^[A-Za-z0-9_-]{1,32}$/.test(code);
  return (
    <form
      noValidate
      className="flex flex-col gap-4"
      onSubmit={async (e) => {
        e.preventDefault();
        setTried(true);
        if (name.trim().length < 2 || !codeOk) return;
        setBusy(true);
        setError(null);
        try {
          if (department) {
            await updateDepartment(department.id, { name: name.trim(), token_prefix: prefix.trim() || null, is_active: active });
          } else {
            await createDepartment(facility.id, { name: name.trim(), code: code.trim(), token_prefix: prefix.trim() || null });
          }
          await qc.invalidateQueries({ queryKey: ["departments"] });
          onClose();
        } catch (err) {
          setError(apiMessage(err, m));
        } finally {
          setBusy(false);
        }
      }}
    >
      {error ? <p role="alert" className="rounded-control border border-warning/40 bg-warning-surface px-3 py-2 text-dense">{error}</p> : null}
      <Field label={m.facilities.department} error={tried && name.trim().length < 2 ? m.common.required : null} required>
        <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={255} />
      </Field>
      {!department ? (
        <Field label={m.facilities.code} hint={m.facilities.deptCodeHint} error={tried && !codeOk ? m.facilities.codeError : null} required>
          <Input value={code} onChange={(e) => setCode(e.target.value)} className="font-mono uppercase" maxLength={32} />
        </Field>
      ) : null}
      <Field label={m.facilities.prefix} hint={m.facilities.prefixHint}>
        <Input value={prefix} onChange={(e) => setPrefix(e.target.value)} className="font-mono uppercase" maxLength={16} />
      </Field>
      {department ? (
        <Checkbox checked={active} onCheckedChange={setActive} hint={m.facilities.activeHint}>
          {m.admin.active}
        </Checkbox>
      ) : null}
      <div className="flex justify-end gap-2 border-t border-line pt-4">
        <Button onClick={onClose}>{m.common.cancel}</Button>
        <Button type="submit" variant="primary" busy={busy}>
          {m.common.save}
        </Button>
      </div>
    </form>
  );
}

/**
 * Issue a link for a waiting-room screen. The token is shown once (the
 * server stores only its hash); it is put on the TV by opening the link or
 * scanning the QR code with the TV's browser.
 */
function DisplayTokenDialog({ department, onClose }: { department: Department | null; onClose: () => void }) {
  const { m, t, tag } = useI18n();
  const { notify } = useToast();
  const [issued, setIssued] = useState<DisplayTokenCreated | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [revoked, setRevoked] = useState(false);
  const close = () => {
    setIssued(null);
    setError(null);
    setRevoked(false);
    onClose();
  };
  const url = issued ? `${window.location.origin}${issued.url_path}` : "";
  return (
    <Dialog open={department !== null} onOpenChange={(o) => !o && close()} title={m.displayTokens.title} description={department?.name} size="md">
      <div className="flex flex-col gap-4">
        <p className="text-dense text-ink-2">{m.displayTokens.intro}</p>
        {error ? <p role="alert" className="rounded-control border border-warning/40 bg-warning-surface px-3 py-2 text-dense">{error}</p> : null}
        {issued && !revoked ? (
          <div className="flex flex-col gap-3 sm:flex-row sm:items-start" data-testid="display-token">
            <QrCode value={url} label={m.displayTokens.qr} size={168} />
            <div className="flex min-w-0 flex-1 flex-col gap-2">
              <code className="block rounded-control border border-line bg-sunken px-2 py-1.5 font-mono text-micro break-all select-all">{url}</code>
              <p className="text-micro text-ink-3">{t(m.displayTokens.expires, { time: formatDateTime(issued.expires_at, tag) })}</p>
              <p className="text-micro text-ink-2">{m.displayTokens.once}</p>
              <div className="flex flex-wrap gap-2">
                <Button size="sm" onClick={() => window.open(issued.url_path, "_blank", "noopener")}>
                  {m.displayTokens.preview}
                </Button>
                {issued.id ? (
                  <Button
                    size="sm"
                    variant="danger"
                    busy={busy}
                    onClick={async () => {
                      setBusy(true);
                      try {
                        await revokeDisplayToken(issued.id!);
                        setRevoked(true);
                        notify(m.displayTokens.revoked);
                      } catch (err) {
                        setError(apiMessage(err, m));
                      } finally {
                        setBusy(false);
                      }
                    }}
                  >
                    {m.displayTokens.revoke}
                  </Button>
                ) : null}
              </div>
            </div>
          </div>
        ) : null}
        {revoked ? <p role="status" className="text-dense text-ink-2">{m.displayTokens.revoked}</p> : null}
        {department ? <ActiveLinks departmentId={department.id} refreshKey={issued?.id ?? ""} /> : null}
        <div className="flex justify-end gap-2 border-t border-line pt-4">
          <Button onClick={close}>{m.common.close}</Button>
          {!issued || revoked ? (
            <Button
              variant="primary"
              busy={busy}
              onClick={async () => {
                if (!department) return;
                setBusy(true);
                setError(null);
                try {
                  setIssued(await createDisplayToken(department.id));
                  setRevoked(false);
                } catch (err) {
                  setError(apiMessage(err, m));
                } finally {
                  setBusy(false);
                }
              }}
            >
              {m.displayTokens.issue}
            </Button>
          ) : null}
        </div>
      </div>
    </Dialog>
  );
}

/** Links already issued for this department (never their tokens), each revocable. */
function ActiveLinks({ departmentId, refreshKey }: { departmentId: string; refreshKey: string }) {
  const { m, t, tag } = useI18n();
  const { notify } = useToast();
  const [busy, setBusy] = useState<string | null>(null);
  const links = useQuery({
    queryKey: ["display-tokens", departmentId, refreshKey],
    queryFn: () => listDisplayTokens(departmentId),
  });
  const active = (links.data ?? []).filter((l) => l.active);
  return (
    <section aria-labelledby="dt-active" className="flex flex-col gap-2 border-t border-line pt-4">
      <h3 id="dt-active" className="text-h3">
        {m.displayTokens.active}
      </h3>
      {links.isPending ? <SkeletonText lines={2} /> : null}
      {links.data && active.length === 0 ? <p className="text-dense text-ink-2">{m.displayTokens.none}</p> : null}
      {active.length > 0 ? (
        <ul className="divide-y divide-line rounded-card border border-line">
          {active.map((l) => (
            <li key={l.id} className="flex flex-wrap items-center gap-3 px-3 py-2">
              <div className="min-w-0 flex-1">
                <p className="text-dense font-medium">{l.label ?? m.displayTokens.unnamed}</p>
                <p className="text-micro text-ink-3">
                  {t(m.displayTokens.issued, { time: formatDateTime(l.created_at, tag) })} ·{" "}
                  {t(m.displayTokens.expires, { time: formatDateTime(l.expires_at, tag) })}
                </p>
              </div>
              <Button
                size="sm"
                variant="quiet"
                busy={busy === l.id}
                onClick={async () => {
                  setBusy(l.id);
                  try {
                    await revokeDisplayToken(l.id);
                    notify(m.displayTokens.revoked);
                    await links.refetch();
                  } catch {
                    notify(m.facilities.errors.generic);
                  } finally {
                    setBusy(null);
                  }
                }}
              >
                {m.displayTokens.revoke}
              </Button>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
