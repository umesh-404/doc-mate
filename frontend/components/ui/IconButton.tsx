"use client";

import { forwardRef } from "react";
import { cn } from "@/lib/utils";
import { Tooltip } from "./Tooltip";

export interface IconButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  /** Accessible name; also shown as a hover/focus hint. */
  label: string;
  tone?: "quiet" | "secondary";
  hint?: boolean;
}

export const IconButton = forwardRef<HTMLButtonElement, IconButtonProps>(function IconButton(
  { label, tone = "quiet", hint = true, className, children, type, ...rest },
  ref,
) {
  const button = (
    <button
      ref={ref}
      type={type ?? "button"}
      aria-label={label}
      className={cn(
        "inline-flex size-control shrink-0 items-center justify-center rounded-control text-ink-2",
        "transition-colors duration-100 hover:bg-sunken hover:text-ink disabled:opacity-50 [&_svg]:size-[18px]",
        tone === "secondary" && "border border-control bg-surface",
        className,
      )}
      {...rest}
    >
      {children}
    </button>
  );
  return hint ? <Tooltip content={label}>{button}</Tooltip> : button;
});
