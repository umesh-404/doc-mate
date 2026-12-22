import { Info, OctagonAlert, TriangleAlert } from "lucide-react";
import { cn } from "@/lib/utils";

export type AlertLevel = "critical" | "warning" | "info";

const levels = {
  critical: {
    Icon: OctagonAlert,
    cls: "border-critical bg-critical-surface [box-shadow:inset_4px_0_0_var(--critical)]",
    icon: "text-critical",
  },
  warning: { Icon: TriangleAlert, cls: "border-warning/40 bg-warning-surface", icon: "text-warning" },
  info: { Icon: Info, cls: "border-info/30 bg-info-surface", icon: "text-info" },
} as const;

/**
 * In-flow, non-interruptive alert (CDS Hooks levels). The level word is
 * visible text (e.g. "Critical") and also prefixes the accessible name.
 * Critical alerts get a single attention cue when they first render, never
 * a continuous animation.
 */
export function Alert({
  level,
  levelLabel,
  title,
  children,
  actions,
  className,
  attention,
}: {
  level: AlertLevel;
  levelLabel: string;
  title?: React.ReactNode;
  children?: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
  attention?: boolean;
}) {
  const l = levels[level];
  return (
    <div
      data-alert={level}
      className={cn(
        "flex gap-3 rounded-card border px-4 py-3 text-ink",
        l.cls,
        level === "critical" && attention && "attention-once",
        className,
      )}
    >
      <l.Icon aria-hidden className={cn("mt-0.5 size-5 shrink-0", l.icon)} />
      <div className="flex min-w-0 flex-1 flex-col gap-1">
        <p className="text-dense">
          <span className={cn("font-semibold", l.icon)}>{levelLabel}</span>
          {title ? <span className="font-semibold text-ink"> · {title}</span> : null}
        </p>
        {children ? <div className="text-body text-ink">{children}</div> : null}
        {actions ? <div className="mt-1 flex flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
    </div>
  );
}
