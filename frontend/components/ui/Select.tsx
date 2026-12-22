"use client";

import { Select as BaseSelect } from "@base-ui/react/select";
import { Check, ChevronDown } from "lucide-react";
import { useFieldControl } from "./Field";
import { cn } from "@/lib/utils";
import { controlClasses } from "./Field";

export interface SelectOption<V extends string> {
  value: V;
  label: string;
  lang?: string;
}

export function Select<V extends string>({
  value,
  onValueChange,
  options,
  placeholder,
  className,
  "aria-label": ariaLabel,
}: {
  value: V | null;
  onValueChange: (v: V) => void;
  options: SelectOption<V>[];
  placeholder?: string;
  className?: string;
  "aria-label"?: string;
}) {
  const field = useFieldControl();
  return (
    <BaseSelect.Root
      items={options}
      value={value}
      onValueChange={(v) => {
        if (v !== null) onValueChange(v as V);
      }}
    >
      <BaseSelect.Trigger
        id={field?.id}
        aria-label={ariaLabel}
        aria-describedby={field?.describedBy}
        aria-invalid={field ? field.invalid : undefined}
        className={cn(controlClasses, "flex items-center justify-between gap-2 text-left", className)}
      >
        <BaseSelect.Value
          className="truncate data-placeholder:text-ink-3"
          placeholder={placeholder}
        />
        <BaseSelect.Icon className="text-ink-3">
          <ChevronDown aria-hidden="true" className="size-4" />
        </BaseSelect.Icon>
      </BaseSelect.Trigger>
      <BaseSelect.Portal>
        <BaseSelect.Positioner sideOffset={4} className="z-50 outline-none" alignItemWithTrigger={false}>
          <BaseSelect.Popup className="max-h-[min(var(--available-height),22rem)] min-w-[var(--anchor-width)] overflow-y-auto rounded-control border border-line bg-surface py-1 shadow-overlay outline-none transition-opacity duration-100 data-ending-style:opacity-0 data-starting-style:opacity-0">
            <BaseSelect.List>
              {options.map((o) => (
                <BaseSelect.Item
                  key={o.value}
                  value={o.value}
                  lang={o.lang}
                  className="grid min-h-target cursor-default grid-cols-[1rem_1fr] items-center gap-2 px-3 py-2 text-dense text-ink outline-none select-none data-highlighted:bg-primary-wash"
                >
                  <BaseSelect.ItemIndicator className="col-start-1 text-primary">
                    <Check aria-hidden="true" className="size-4" />
                  </BaseSelect.ItemIndicator>
                  <BaseSelect.ItemText className="col-start-2">{o.label}</BaseSelect.ItemText>
                </BaseSelect.Item>
              ))}
            </BaseSelect.List>
          </BaseSelect.Popup>
        </BaseSelect.Positioner>
      </BaseSelect.Portal>
    </BaseSelect.Root>
  );
}
