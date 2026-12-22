"use client";

import { LifeBuoy } from "lucide-react";
import { Popover } from "@/components/ui/Popover";
import { useI18n } from "@/lib/i18n/client";

/** Same place on every screen (WCAG 3.2.6 Consistent Help). */
export function HelpPopover() {
  const { m } = useI18n();
  return (
    <Popover
      title={m.header.helpTitle}
      trigger={
        <button
          type="button"
          aria-label={m.common.help}
          className="inline-flex size-8 items-center justify-center rounded-control text-ink-2 hover:bg-sunken hover:text-ink pointer-coarse:size-10"
        >
          <LifeBuoy aria-hidden className="size-4" />
        </button>
      }
    >
      <p className="text-dense text-ink-2">{m.header.helpBody}</p>
    </Popover>
  );
}
