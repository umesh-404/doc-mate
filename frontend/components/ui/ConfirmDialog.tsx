"use client";

import { useRef } from "react";
import { useI18n } from "@/lib/i18n/client";
import { Button } from "./Button";
import { Dialog } from "./Dialog";

/** Confirmation for irreversible actions only. Cancel has initial focus. */
export function ConfirmDialog({
  open,
  onOpenChange,
  title,
  body,
  confirmLabel,
  onConfirm,
  destructive = true,
  busy,
}: {
  open: boolean;
  onOpenChange: (o: boolean) => void;
  title: React.ReactNode;
  body: React.ReactNode;
  confirmLabel: string;
  onConfirm: () => void;
  destructive?: boolean;
  busy?: boolean;
}) {
  const { m } = useI18n();
  const cancelRef = useRef<HTMLButtonElement>(null);
  return (
    <Dialog
      open={open}
      onOpenChange={onOpenChange}
      title={title}
      size="sm"
      initialFocus={cancelRef}
      footer={
        <>
          <Button ref={cancelRef} onClick={() => onOpenChange(false)}>
            {m.common.cancel}
          </Button>
          <Button variant={destructive ? "danger" : "primary"} onClick={onConfirm} busy={busy}>
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className="text-body text-ink-2">{body}</div>
    </Dialog>
  );
}
