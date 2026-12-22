"use client";

import { Checkbox as BaseCheckbox } from "@base-ui/react/checkbox";
import { Check } from "lucide-react";
import { cn } from "@/lib/utils";

export function Checkbox({
  checked,
  onCheckedChange,
  children,
  hint,
  className,
  disabled,
  name,
}: {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  children: React.ReactNode;
  hint?: React.ReactNode;
  className?: string;
  disabled?: boolean;
  name?: string;
}) {
  return (
    <label className={cn("flex min-h-target cursor-pointer items-start gap-3 text-dense text-ink", disabled && "cursor-not-allowed opacity-60", className)}>
      <BaseCheckbox.Root
        name={name}
        checked={checked}
        disabled={disabled}
        onCheckedChange={(c) => onCheckedChange(Boolean(c))}
        className="mt-0.5 flex size-5 shrink-0 items-center justify-center rounded-[4px] border-2 border-control bg-surface text-on-primary data-checked:border-primary data-checked:bg-primary focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus"
      >
        <BaseCheckbox.Indicator className="flex data-unchecked:hidden">
          <Check aria-hidden="true" strokeWidth={3} className="size-3.5" />
        </BaseCheckbox.Indicator>
      </BaseCheckbox.Root>
      <span className="flex flex-col gap-0.5">
        <span>{children}</span>
        {hint ? <span className="text-micro text-ink-3">{hint}</span> : null}
      </span>
    </label>
  );
}
