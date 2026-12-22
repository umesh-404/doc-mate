import { Check, FileScan } from "lucide-react";
import { cn } from "@/lib/utils";

/**
 * Pencil: machine-extracted or drafted, not yet confirmed by a person.
 * Graphite tone, dashed underline and a visible "Not verified" word, so the
 * state survives print, forced colours and colour blindness.
 */
export function PencilValue({
  children,
  label,
  className,
  showTag = true,
}: {
  children: React.ReactNode;
  /** Localised "Not verified". */
  label: string;
  className?: string;
  showTag?: boolean;
}) {
  return (
    <span className={cn("inline", className)} data-verify="pencil">
      <span className="pencil">{children}</span>
      {showTag ? (
        <span className="ml-1.5 inline-flex translate-y-[-1px] items-center gap-0.5 rounded-[3px] border border-dashed border-pencil/60 px-1 align-middle text-micro whitespace-nowrap text-pencil">
          <FileScan aria-hidden className="size-3" />
          {label}
        </span>
      ) : (
        <span className="sr-only"> ({label})</span>
      )}
    </span>
  );
}

/** Ink: confirmed by a person. Solid, full contrast, optional quiet tick. */
export function InkValue({
  children,
  label,
  className,
  showTick = false,
}: {
  children: React.ReactNode;
  /** Localised "Verified". */
  label: string;
  className?: string;
  showTick?: boolean;
}) {
  return (
    <span className={cn("ink", className)} data-verify="ink">
      {children}
      {showTick ? (
        <Check aria-label={label} role="img" className="ml-1 inline size-3.5 translate-y-[-1px] text-normal" />
      ) : (
        <span className="sr-only"> ({label})</span>
      )}
    </span>
  );
}
