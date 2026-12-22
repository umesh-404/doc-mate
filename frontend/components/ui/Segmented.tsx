"use client";

import { Radio } from "@base-ui/react/radio";
import { RadioGroup } from "@base-ui/react/radio-group";
import { useFieldControl } from "./Field";
import { cn } from "@/lib/utils";

/**
 * Single choice from 2 to 4 short options (sex, density). No option is
 * preselected unless the caller passes a value: a silent default on a
 * demographic field produces wrong records.
 */
export function Segmented<V extends string>({
  value,
  onValueChange,
  options,
  "aria-label": ariaLabel,
  onBlur,
  vertical = false,
}: {
  value: V | null;
  onValueChange: (v: V) => void;
  options: { value: V; label: string }[];
  "aria-label"?: string;
  onBlur?: () => void;
  /** Stack options (for longer labels such as reasons). */
  vertical?: boolean;
}) {
  const field = useFieldControl();
  return (
    <RadioGroup
      value={value ?? undefined}
      onValueChange={(v) => onValueChange(v as V)}
      aria-labelledby={field?.labelId}
      aria-label={ariaLabel}
      aria-describedby={field?.describedBy}
      aria-invalid={field ? field.invalid : undefined}
      id={field?.id}
      onBlur={onBlur}
      className={cn(
        "inline-flex w-full max-w-md rounded-control border border-control bg-surface p-0.5",
        vertical && "flex-col",
        field?.invalid && "border-2 border-critical",
      )}
    >
      {options.map((o) => (
        <label
          key={o.value}
          className={cn(
            "relative flex min-h-[calc(var(--control-h)-6px)] flex-1 cursor-pointer items-center justify-center rounded-[4px] px-3 text-dense text-ink-2 has-data-checked:bg-primary has-data-checked:text-on-primary has-focus-visible:outline-2 has-focus-visible:outline-offset-1 has-focus-visible:outline-focus",
            vertical && "justify-start py-1.5",
          )}
        >
          <Radio.Root value={o.value} className="peer absolute inset-0 opacity-0" />
          <span className={cn("pointer-events-none", !vertical && "whitespace-nowrap")}>{o.label}</span>
        </label>
      ))}
    </RadioGroup>
  );
}
