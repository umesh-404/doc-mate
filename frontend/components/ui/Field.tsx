"use client";

import { createContext, useContext, useId } from "react";
import { useI18n } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";

/**
 * Label + hint + error wiring for any control.
 *
 * Errors are passed in by the form only after the user has interacted with
 * the field (blur) or tried to submit, never on first render. While an error
 * is shown it is listed in aria-describedby and aria-invalid is "true";
 * otherwise aria-invalid is "false" so screen readers do not announce an
 * untouched required field as invalid.
 */

interface FieldCtx {
  id: string;
  labelId: string;
  describedBy: string | undefined;
  invalid: boolean;
  required: boolean;
}
const FieldContext = createContext<FieldCtx | null>(null);

export function useFieldControl(): FieldCtx | null {
  return useContext(FieldContext);
}

export function Field({
  label,
  hint,
  error,
  required,
  children,
  className,
  id: idProp,
}: {
  label: React.ReactNode;
  hint?: React.ReactNode;
  error?: string | null;
  required?: boolean;
  children: React.ReactNode;
  className?: string;
  id?: string;
}) {
  const { m } = useI18n();
  const auto = useId();
  const id = idProp ?? `f${auto}`;
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  const describedBy = [errorId, hintId].filter(Boolean).join(" ") || undefined;
  return (
    <FieldContext.Provider value={{ id, labelId: `${id}-label`, describedBy, invalid: Boolean(error), required: Boolean(required) }}>
      <div className={cn("group/field flex min-w-0 flex-col gap-1.5", className)} data-invalid={error ? "" : undefined}>
        <label id={`${id}-label`} htmlFor={id} className="flex flex-wrap items-baseline gap-x-2 text-label font-medium text-ink">
          <span>{label}</span>
          {required ? <span className="text-micro font-normal text-ink-3">{m.common.required}</span> : null}
        </label>
        {children}
        {hint ? (
          <p id={hintId} className="text-micro text-ink-3">
            {hint}
          </p>
        ) : null}
        {error ? (
          <p id={errorId} className="flex items-start gap-1.5 text-label font-medium text-critical">
            <svg aria-hidden="true" viewBox="0 0 16 16" className="mt-[3px] size-3.5 shrink-0" fill="currentColor">
              <path d="M5.2 1h5.6L15 5.2v5.6L10.8 15H5.2L1 10.8V5.2L5.2 1Zm2.05 3.5v4.25h1.5V4.5h-1.5Zm0 5.5v1.5h1.5V10h-1.5Z" />
            </svg>
            <span>{error}</span>
          </p>
        ) : null}
      </div>
    </FieldContext.Provider>
  );
}

export const controlClasses =
  "block w-full min-w-0 rounded-control border border-control bg-surface px-3 text-ink h-control " +
  "text-base pointer-fine:text-[0.9375rem] placeholder:text-ink-3 " +
  "transition-[border-color,box-shadow] duration-100 " +
  "focus:outline-2 focus:outline-offset-0 focus:outline-focus focus:border-focus " +
  "aria-invalid:border-critical aria-invalid:border-2 disabled:bg-sunken disabled:text-ink-3";

export function Input({
  className,
  ...rest
}: React.ComponentProps<"input">) {
  const field = useFieldControl();
  return (
    <input
      id={field?.id}
      aria-describedby={field?.describedBy}
      aria-invalid={field ? field.invalid : undefined}
      aria-required={field?.required || undefined}
      className={cn(controlClasses, className)}
      {...rest}
    />
  );
}

export function Textarea({
  className,
  ...rest
}: React.ComponentProps<"textarea">) {
  const field = useFieldControl();
  return (
    <textarea
      id={field?.id}
      aria-describedby={field?.describedBy}
      aria-invalid={field ? field.invalid : undefined}
      className={cn(controlClasses, "h-auto min-h-24 py-2", className)}
      {...rest}
    />
  );
}
