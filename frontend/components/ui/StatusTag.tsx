import { Ban, Check, CircleHelp, CloudOff, FileScan, Info, OctagonAlert, TriangleAlert } from "lucide-react";
import { cn } from "@/lib/utils";

export type StatusTone = "critical" | "warning" | "normal" | "info" | "pencil" | "neutral" | "offline";

const tones: Record<StatusTone, { cls: string; Icon: React.ComponentType<{ className?: string; "aria-hidden"?: boolean }> | null }> = {
  critical: { cls: "bg-critical-surface text-critical border-critical/40", Icon: OctagonAlert },
  warning: { cls: "bg-warning-surface text-warning border-warning/35", Icon: TriangleAlert },
  normal: { cls: "bg-normal-surface text-normal border-normal/30", Icon: Check },
  info: { cls: "bg-info-surface text-info border-info/30", Icon: Info },
  pencil: { cls: "bg-pencil-surface text-pencil border-pencil/50 border-dashed", Icon: FileScan },
  neutral: { cls: "bg-sunken text-ink-2 border-line", Icon: null },
  offline: { cls: "bg-sunken text-ink-2 border-line", Icon: CloudOff },
};

/**
 * Status as icon + word, never colour alone. Use for document state,
 * verification state, alert level. Normal values are plain ink; do not tag
 * every in-range value green.
 */
export function StatusTag({
  tone,
  children,
  icon,
  className,
  size = "md",
}: {
  tone: StatusTone;
  children: React.ReactNode;
  icon?: "none" | "unknown" | "rejected";
  className?: string;
  size?: "md" | "sm";
}) {
  const t = tones[tone];
  const Icon = icon === "none" ? null : icon === "unknown" ? CircleHelp : icon === "rejected" ? Ban : t.Icon;
  return (
    <span
      data-status={tone}
      className={cn(
        "inline-flex max-w-full shrink-0 items-center gap-1 rounded-[4px] border font-medium whitespace-nowrap",
        size === "md" ? "h-6 px-1.5 text-label" : "h-5 px-1 text-micro",
        t.cls,
        className,
      )}
    >
      {Icon ? <Icon aria-hidden className={size === "md" ? "size-3.5" : "size-3"} /> : null}
      <span className="truncate">{children}</span>
    </span>
  );
}
