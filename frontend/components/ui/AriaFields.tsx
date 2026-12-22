"use client";

/**
 * React Aria is used surgically where Base UI is thin: locale-aware number
 * entry, segmented date entry and an IME-safe combobox for Indic input.
 * React Aria ships no hi/ta/te strings, so every accessible name comes from
 * our own dictionaries via the surrounding <Field>.
 */

import { parseDate, type CalendarDate } from "@internationalized/date";
import { Check, ChevronDown } from "lucide-react";
import {
  ComboBox as AriaComboBox,
  Button as AriaButton,
  DateField as AriaDateField,
  DateInput,
  DateSegment,
  I18nProvider,
  Input as AriaInput,
  ListBox,
  ListBoxItem,
  NumberField as AriaNumberField,
  Popover as AriaPopover,
} from "react-aria-components";
import { useI18n } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";
import { controlClasses, useFieldControl } from "./Field";

export function NumberField({
  value,
  onChange,
  minValue,
  maxValue,
  onBlur,
  className,
}: {
  value: number | null;
  onChange: (v: number | null) => void;
  minValue?: number;
  maxValue?: number;
  onBlur?: () => void;
  className?: string;
}) {
  const field = useFieldControl();
  const { tag } = useI18n();
  return (
    <I18nProvider locale={tag}>
      <AriaNumberField
        value={value ?? Number.NaN}
        onChange={(v) => onChange(Number.isNaN(v) ? null : v)}
        minValue={minValue}
        maxValue={maxValue}
        isInvalid={field?.invalid}
        aria-labelledby={field?.labelId}
        aria-describedby={field?.describedBy}
        formatOptions={{ maximumFractionDigits: 0, useGrouping: false }}
        onBlur={onBlur}
        className={className}
      >
        <AriaInput id={field?.id} className={cn(controlClasses, "tabular w-28")} inputMode="numeric" />
      </AriaNumberField>
    </I18nProvider>
  );
}

export function DateField({
  value,
  onChange,
  maxValue,
  onBlur,
}: {
  value: string | null;
  onChange: (iso: string | null) => void;
  maxValue?: string;
  onBlur?: () => void;
}) {
  const field = useFieldControl();
  const { tag } = useI18n();
  let parsed: CalendarDate | null = null;
  try {
    parsed = value ? parseDate(value) : null;
  } catch {
    parsed = null;
  }
  return (
    // en-GB order (day, month, year) matches Indian paperwork in every locale.
    <I18nProvider locale={tag.startsWith("en") ? "en-GB" : tag}>
      <AriaDateField
        value={parsed}
        onChange={(d) => onChange(d ? d.toString() : null)}
        maxValue={maxValue ? parseDate(maxValue) : undefined}
        isInvalid={field?.invalid}
        aria-labelledby={field?.labelId}
        aria-describedby={field?.describedBy}
        onBlur={onBlur}
        granularity="day"
      >
        <DateInput
          className={cn(controlClasses, "inline-flex w-auto min-w-44 items-center gap-0.5 tabular")}
        >
          {(segment) => (
            <DateSegment
              segment={segment}
              className="rounded-[3px] px-0.5 outline-none data-[focused]:bg-primary data-[focused]:text-on-primary data-[placeholder]:text-ink-3"
            />
          )}
        </DateInput>
      </AriaDateField>
    </I18nProvider>
  );
}

export function ComboBox<V extends string>({
  value,
  onChange,
  options,
  placeholder,
  buttonLabel,
}: {
  value: V | null;
  onChange: (v: V | null) => void;
  options: { value: V; label: string }[];
  placeholder?: string;
  /** Accessible name of the open button (our own string; no ta/te in RAC). */
  buttonLabel: string;
}) {
  const field = useFieldControl();
  return (
    <AriaComboBox
      selectedKey={value}
      onSelectionChange={(k) => onChange((k as V) ?? null)}
      aria-labelledby={field?.labelId}
      aria-describedby={field?.describedBy}
      isInvalid={field?.invalid}
      menuTrigger="focus"
      className="relative"
    >
      <div className="relative">
        <AriaInput id={field?.id} placeholder={placeholder} className={cn(controlClasses, "pr-10")} />
        <AriaButton
          aria-label={buttonLabel}
          className="absolute inset-y-0 right-0 flex w-10 items-center justify-center text-ink-3"
        >
          <ChevronDown aria-hidden className="size-4" />
        </AriaButton>
      </div>
      <AriaPopover className="w-[var(--trigger-width)] rounded-control border border-line bg-surface py-1 shadow-overlay outline-none">
        <ListBox className="max-h-72 overflow-y-auto outline-none">
          {options.map((o) => (
            <ListBoxItem
              key={o.value}
              id={o.value}
              textValue={o.label}
              className="flex min-h-target cursor-default items-center gap-2 px-3 py-2 text-dense text-ink outline-none data-[focused]:bg-primary-wash"
            >
              {({ isSelected }) => (
                <>
                  <span className="w-4">{isSelected ? <Check aria-hidden className="size-4 text-primary" /> : null}</span>
                  {o.label}
                </>
              )}
            </ListBoxItem>
          ))}
        </ListBox>
      </AriaPopover>
    </AriaComboBox>
  );
}
