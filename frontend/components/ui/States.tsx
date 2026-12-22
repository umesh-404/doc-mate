"use client";

import { CloudOff, FileWarning, Hourglass } from "lucide-react";
import { ApiError } from "@/lib/api/client";
import { useI18n } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";
import { Button } from "./Button";

export function EmptyState({
  title,
  body,
  action,
  className,
}: {
  title: React.ReactNode;
  body?: React.ReactNode;
  action?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col items-start gap-2 border-l-2 border-line py-2 pl-4", className)}>
      <p className="text-h3 text-ink">{title}</p>
      {body ? <p className="max-w-prose text-dense text-ink-2">{body}</p> : null}
      {action ? <div className="mt-1">{action}</div> : null}
    </div>
  );
}

/**
 * Error copy always answers three questions: what happened, what is safe,
 * what to do. Never "Something went wrong".
 */
export function ErrorState({
  what,
  safe,
  action,
  onRetry,
  reference,
  className,
}: {
  what: React.ReactNode;
  safe: React.ReactNode;
  action: React.ReactNode;
  onRetry?: () => void;
  reference?: string;
  className?: string;
}) {
  const { m, t } = useI18n();
  return (
    <div role="alert" className={cn("flex gap-3 rounded-card border border-warning/40 bg-warning-surface px-4 py-3", className)}>
      <FileWarning aria-hidden className="mt-0.5 size-5 shrink-0 text-warning" />
      <div className="flex min-w-0 flex-col gap-1 text-dense">
        <p className="font-semibold text-ink">{what}</p>
        <p className="text-ink-2">{safe}</p>
        <p className="text-ink-2">{action}</p>
        {reference ? <p className="font-mono text-micro text-ink-3">{t(m.states.crashRef, { ref: reference })}</p> : null}
        {onRetry ? (
          <div className="mt-1">
            <Button size="sm" onClick={onRetry}>
              {m.common.retry}
            </Button>
          </div>
        ) : null}
      </div>
    </div>
  );
}

/** Maps an API error to the right state: offline, pending backend, or error. */
export function QueryErrorState({
  error,
  onRetry,
  feature,
}: {
  error: unknown;
  onRetry?: () => void;
  /** Endpoint name shown when the server does not have this feature yet. */
  feature?: string;
}) {
  const { m } = useI18n();
  if (error instanceof ApiError && error.isNetwork) {
    return (
      <div className="flex gap-3 rounded-card border border-line bg-sunken px-4 py-3 text-dense">
        <CloudOff aria-hidden className="mt-0.5 size-5 shrink-0 text-ink-2" />
        <div className="flex flex-col gap-1">
          <p className="font-semibold text-ink">{m.states.offlineTitle}</p>
          <p className="text-ink-2">{m.states.offlineSafe}</p>
          <p className="text-ink-2">{m.states.offlineAction}</p>
        </div>
      </div>
    );
  }
  if (error instanceof ApiError && error.isMissingEndpoint && feature) {
    return <PendingBackend feature={feature} />;
  }
  return (
    <ErrorState
      what={
        error instanceof ApiError
          ? `${m.states.loadErrorTitle} (${error.status} ${error.code})`
          : m.states.loadErrorTitle
      }
      safe={m.states.loadErrorSafe}
      action={m.states.loadErrorAction}
      onRetry={onRetry}
    />
  );
}

export function PendingBackend({ feature }: { feature: string }) {
  const { m, t } = useI18n();
  return (
    <div className="flex gap-3 rounded-card border border-dashed border-control bg-surface px-4 py-3 text-dense">
      <Hourglass aria-hidden className="mt-0.5 size-5 shrink-0 text-ink-3" />
      <div className="flex flex-col gap-1">
        <p className="font-semibold text-ink">{m.states.pendingBackendTitle}</p>
        <p className="text-ink-2">
          {t(m.states.pendingBackendBody, { feature })}
        </p>
      </div>
    </div>
  );
}
