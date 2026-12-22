"use client";

import { Cloud, CloudOff, RefreshCw, TriangleAlert } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { Sheet } from "@/components/ui/Sheet";
import { StatusTag } from "@/components/ui/StatusTag";
import { formatRelative, formatTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { useOffline } from "@/lib/offline/provider";
import type { OutboxView } from "@/lib/offline/outbox";

/** Header pill: icon + words, never colour alone. Opens the sync panel. */
export function SyncStatus() {
  const { online, pendingCount, attentionCount, syncing } = useOffline();
  const { m, p } = useI18n();
  const [open, setOpen] = useState(false);

  let Icon = Cloud;
  let text = m.sync.online;
  let tone = "text-ink-2";
  if (!online) {
    Icon = CloudOff;
    text = pendingCount > 0 ? p(pendingCount, m.sync.queued) : m.sync.offline;
    tone = "text-ink";
  } else if (attentionCount > 0) {
    Icon = TriangleAlert;
    text = m.sync.problem;
    tone = "text-warning";
  } else if (syncing || pendingCount > 0) {
    Icon = RefreshCw;
    text = m.sync.syncing;
  }

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className={`inline-flex h-8 max-w-[12rem] items-center gap-1.5 rounded-control px-2 text-label hover:bg-sunken pointer-coarse:h-10 ${tone}`}
        aria-haspopup="dialog"
      >
        <Icon aria-hidden className="size-4 shrink-0" />
        <span className="truncate max-sm:sr-only">{text}</span>
        {pendingCount + attentionCount > 0 ? (
          <span className="tabular rounded-[3px] bg-sunken px-1 font-mono text-micro text-ink">
            {pendingCount + attentionCount}
          </span>
        ) : null}
      </button>
      <SyncPanel open={open} onOpenChange={setOpen} />
    </>
  );
}

function kindLabel(kind: OutboxView["kind"], m: ReturnType<typeof useI18n>["m"]): string {
  if (kind === "create_patient") return m.sync.kindPatient;
  if (kind === "upload_document") return m.sync.kindUpload;
  return m.sync.kindVerify;
}

function SyncPanel({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const { outbox, online, syncNow, retryItem, discardItem, syncing } = useOffline();
  const { m, tag } = useI18n();
  const [discarding, setDiscarding] = useState<string | null>(null);
  return (
    <>
    <ConfirmDialog
      open={discarding !== null}
      onOpenChange={(o) => !o && setDiscarding(null)}
      title={m.sync.discard}
      body={m.sync.discardConfirm}
      confirmLabel={m.sync.discard}
      onConfirm={() => {
        if (discarding) void discardItem(discarding);
        setDiscarding(null);
      }}
    />
    <Sheet open={open} onOpenChange={onOpenChange} title={m.sync.panelTitle}>
      <div className="flex flex-col gap-4 p-5">
        <div className="flex items-center justify-between gap-3">
          <StatusTag tone={online ? "neutral" : "offline"} icon={online ? "none" : undefined}>
            {online ? m.sync.online : m.sync.offline}
          </StatusTag>
          <Button size="sm" onClick={() => void syncNow()} disabled={!online || outbox.length === 0} busy={syncing}>
            <RefreshCw aria-hidden />
            {m.sync.syncNow}
          </Button>
        </div>
        {outbox.length === 0 ? (
          <p className="text-dense text-ink-2">{m.sync.panelEmpty}</p>
        ) : (
          <ul className="divide-y divide-line border-y border-line">
            {outbox.map((item) => (
              <li key={item.id} className="flex flex-col gap-1.5 py-3">
                <div className="flex items-baseline justify-between gap-3">
                  <span className="text-dense font-medium text-ink">{kindLabel(item.kind, m)}</span>
                  <span className="text-micro text-ink-3" title={formatTime(item.createdAt, tag)}>
                    {formatRelative(item.createdAt, tag)}
                  </span>
                </div>
                {item.label ? <span className="truncate text-dense text-ink-2">{item.label}</span> : null}
                <div className="flex flex-wrap items-center gap-2">
                  <StatusTag
                    size="sm"
                    tone={item.state === "conflict" || item.state === "failed" ? "warning" : "neutral"}
                    icon={item.state === "pending" || item.state === "inflight" ? "none" : undefined}
                  >
                    {item.state === "pending"
                      ? item.lastError === "waiting_for_patient"
                        ? m.sync.waitingForPatient
                        : m.sync.stateQueued
                      : item.state === "inflight"
                        ? m.sync.stateSending
                        : item.state === "conflict"
                          ? m.sync.stateConflict
                          : m.sync.stateFailed}
                  </StatusTag>
                  {item.lastError && item.state !== "pending" ? (
                    <span className="text-micro text-ink-3">{item.lastError}</span>
                  ) : null}
                </div>
                {item.state === "conflict" || item.state === "failed" ? (
                  <div className="flex gap-2">
                    <Button size="sm" onClick={() => void retryItem(item.id)}>
                      {m.sync.retry}
                    </Button>
                    <Button
                      size="sm"
                      variant="danger"
                      onClick={() => setDiscarding(item.id)}
                    >
                      {m.sync.discard}
                    </Button>
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </div>
    </Sheet>
    </>
  );
}
