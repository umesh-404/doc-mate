"use client";

import { Tabs as BaseTabs } from "@base-ui/react/tabs";
import { cn } from "@/lib/utils";

export function Tabs<V extends string>({
  value,
  onValueChange,
  tabs,
  children,
  "aria-label": ariaLabel,
  className,
  size = "md",
}: {
  value: V;
  onValueChange: (v: V) => void;
  tabs: { value: V; label: React.ReactNode }[];
  children: React.ReactNode;
  "aria-label": string;
  className?: string;
  size?: "md" | "sm";
}) {
  return (
    <BaseTabs.Root value={value} onValueChange={(v) => onValueChange(v as V)} className={className}>
      <BaseTabs.List aria-label={ariaLabel} className="relative flex gap-1 border-b border-line">
        {tabs.map((t) => (
          <BaseTabs.Tab
            key={t.value}
            value={t.value}
            className={cn(
              "relative -mb-px inline-flex items-center gap-1.5 border-b-2 border-transparent px-3 font-medium text-ink-2 outline-none hover:text-ink",
              "data-active:border-primary data-active:text-ink focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus [&_svg]:size-4",
              size === "md" ? "h-control text-dense" : "min-h-target h-8 text-label",
            )}
          >
            {t.label}
          </BaseTabs.Tab>
        ))}
      </BaseTabs.List>
      {children}
    </BaseTabs.Root>
  );
}

export function TabPanel({
  value,
  children,
  className,
}: {
  value: string;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <BaseTabs.Panel value={value} className={cn("outline-none focus-visible:outline-2 focus-visible:outline-focus", className)}>
      {children}
    </BaseTabs.Panel>
  );
}
