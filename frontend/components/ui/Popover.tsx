"use client";

import { Popover as BasePopover } from "@base-ui/react/popover";

export function Popover({
  trigger,
  title,
  children,
  side = "bottom",
  align = "end",
  open,
  onOpenChange,
}: {
  trigger: React.ReactElement<Record<string, unknown>>;
  title?: React.ReactNode;
  children: React.ReactNode;
  side?: "top" | "bottom" | "left" | "right";
  align?: "start" | "center" | "end";
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
}) {
  return (
    <BasePopover.Root open={open} onOpenChange={onOpenChange}>
      <BasePopover.Trigger render={trigger} />
      <BasePopover.Portal>
        <BasePopover.Positioner side={side} align={align} sideOffset={6} collisionPadding={8} className="z-50">
          <BasePopover.Popup className="w-[min(22rem,calc(100vw-1rem))] origin-[var(--transform-origin)] rounded-card border border-line bg-surface p-4 text-ink shadow-overlay outline-none transition-[opacity,transform] duration-150 data-ending-style:scale-[0.98] data-ending-style:opacity-0 data-starting-style:scale-[0.98] data-starting-style:opacity-0">
            {title ? <BasePopover.Title className="mb-2 text-h3">{title}</BasePopover.Title> : null}
            {children}
          </BasePopover.Popup>
        </BasePopover.Positioner>
      </BasePopover.Portal>
    </BasePopover.Root>
  );
}
