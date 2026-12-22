"use client";

import { Toast as BaseToast } from "@base-ui/react/toast";
import { X } from "lucide-react";
import { useI18n } from "@/lib/i18n/client";

/**
 * Transient confirmations only ("Password changed", "3 values confirmed").
 * Never for errors that need action and never for clinical information.
 */
export const ToastProvider = BaseToast.Provider;

export function useToast() {
  const manager = BaseToast.useToastManager();
  return {
    notify: (title: string, description?: string) =>
      manager.add({ title, description, timeout: 5000 }),
  };
}

export function ToastViewport() {
  const { toasts } = BaseToast.useToastManager();
  const { m } = useI18n();
  return (
    <BaseToast.Portal>
      <BaseToast.Viewport className="fixed right-4 bottom-[max(1rem,env(safe-area-inset-bottom))] z-[60] flex w-[min(22rem,calc(100vw-2rem))] flex-col gap-2">
        {toasts.map((toast) => (
          <BaseToast.Root
            key={toast.id}
            toast={toast}
            className="flex items-start gap-3 rounded-card border border-line bg-ink px-4 py-3 text-paper shadow-overlay transition-[opacity,transform] duration-200 data-ending-style:translate-y-2 data-ending-style:opacity-0 data-starting-style:translate-y-2 data-starting-style:opacity-0"
          >
            <div className="flex min-w-0 flex-1 flex-col gap-0.5">
              <BaseToast.Title className="text-dense font-semibold" />
              <BaseToast.Description className="text-label opacity-85" />
            </div>
            <BaseToast.Close aria-label={m.common.close} className="-mr-1 inline-flex size-7 items-center justify-center rounded-control hover:bg-white/10">
              <X aria-hidden className="size-4" />
            </BaseToast.Close>
          </BaseToast.Root>
        ))}
      </BaseToast.Viewport>
    </BaseToast.Portal>
  );
}
