"use client";

import { Dialog as BaseDialog } from "@base-ui/react/dialog";
import { X } from "lucide-react";
import { useI18n } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";

/**
 * Modal dialog: only for things that must block (confirm a destructive
 * action, the session lock). Non-blocking information never uses a modal.
 */
export function Dialog({
  open,
  onOpenChange,
  title,
  description,
  children,
  footer,
  dismissible = true,
  size = "md",
  initialFocus,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: React.ReactNode;
  description?: React.ReactNode;
  children?: React.ReactNode;
  footer?: React.ReactNode;
  /** False for the session lock: no Esc, no outside click, no close button. */
  dismissible?: boolean;
  size?: "sm" | "md" | "lg";
  initialFocus?: React.RefObject<HTMLElement | null>;
}) {
  const { m } = useI18n();
  return (
    <BaseDialog.Root
      open={open}
      onOpenChange={(next, details) => {
        if (!dismissible && !next && details.reason !== "close-press") return;
        onOpenChange(next);
      }}
      disablePointerDismissal={!dismissible}
    >
      <BaseDialog.Portal>
        <BaseDialog.Backdrop className="fixed inset-0 z-50 bg-[var(--scrim)] transition-opacity duration-200 data-ending-style:opacity-0 data-starting-style:opacity-0" />
        <BaseDialog.Popup
          initialFocus={initialFocus}
          className={cn(
            "fixed top-1/2 left-1/2 z-50 max-h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] -translate-x-1/2 -translate-y-1/2 overflow-y-auto",
            "rounded-card border border-line bg-surface text-ink shadow-overlay outline-none",
            "transition-[opacity,transform] duration-200 ease-out data-ending-style:scale-[0.98] data-ending-style:opacity-0 data-starting-style:scale-[0.98] data-starting-style:opacity-0",
            size === "sm" && "max-w-sm",
            size === "md" && "max-w-lg",
            size === "lg" && "max-w-3xl",
          )}
        >
          <div className="flex items-start justify-between gap-4 border-b border-line px-5 py-4">
            <div className="flex min-w-0 flex-col gap-1">
              <BaseDialog.Title className="text-h2 text-ink">{title}</BaseDialog.Title>
              {description ? (
                <BaseDialog.Description className="text-dense text-ink-2">{description}</BaseDialog.Description>
              ) : null}
            </div>
            {dismissible ? (
              <BaseDialog.Close
                aria-label={m.common.close}
                className="-mr-2 inline-flex size-control shrink-0 items-center justify-center rounded-control text-ink-2 hover:bg-sunken"
              >
                <X aria-hidden="true" className="size-[18px]" />
              </BaseDialog.Close>
            ) : null}
          </div>
          {children ? <div className="px-5 py-4">{children}</div> : null}
          {footer ? (
            <div className="flex flex-wrap items-center justify-end gap-2 border-t border-line px-5 py-3">{footer}</div>
          ) : null}
        </BaseDialog.Popup>
      </BaseDialog.Portal>
    </BaseDialog.Root>
  );
}
