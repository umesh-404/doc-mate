"use client";

import { Dialog as BaseDialog } from "@base-ui/react/dialog";
import { X } from "lucide-react";
import { useI18n } from "@/lib/i18n/client";

/**
 * Non-modal side panel (source viewer, sync panel). The page behind stays
 * readable and interactive, so the doctor can compare source and snapshot.
 */
export function Sheet({
  open,
  onOpenChange,
  title,
  description,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: React.ReactNode;
  description?: React.ReactNode;
  children: React.ReactNode;
}) {
  const { m } = useI18n();
  return (
    <BaseDialog.Root open={open} onOpenChange={onOpenChange} modal={false} disablePointerDismissal>
      <BaseDialog.Portal>
        <BaseDialog.Popup
          className="fixed inset-y-0 right-0 z-40 flex w-full max-w-[min(42rem,100vw)] flex-col border-l border-line bg-surface shadow-overlay outline-none transition-transform duration-200 ease-out data-ending-style:translate-x-full data-starting-style:translate-x-full sm:top-header"
        >
          <div className="flex items-start justify-between gap-4 border-b border-line px-5 py-3">
            <div className="flex min-w-0 flex-col gap-0.5">
              <BaseDialog.Title className="text-h3 text-ink">{title}</BaseDialog.Title>
              {description ? (
                <BaseDialog.Description className="text-micro text-ink-3">{description}</BaseDialog.Description>
              ) : null}
            </div>
            <BaseDialog.Close
              aria-label={m.common.close}
              className="-mr-2 inline-flex size-control shrink-0 items-center justify-center rounded-control text-ink-2 hover:bg-sunken"
            >
              <X aria-hidden="true" className="size-[18px]" />
            </BaseDialog.Close>
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto">{children}</div>
        </BaseDialog.Popup>
      </BaseDialog.Portal>
    </BaseDialog.Root>
  );
}
