"use client";

import { FileText } from "lucide-react";
import type { Citation } from "@/lib/api/types";
import { useI18n } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";
import { useOpenSource } from "./SourceViewer";

/**
 * Opens the source viewer at the cited document: at the cited page and box
 * when the citation carries them. The citation's own verbatim quote, when
 * present, wins over the caller's fallback text for the highlight.
 */
export function CitationChip({
  citation,
  quote,
  className,
}: {
  citation: Citation;
  quote?: string;
  className?: string;
}) {
  const { m, t } = useI18n();
  const open = useOpenSource();
  return (
    <button
      type="button"
      data-citation
      onClick={() => open?.({ citation, quote: citation.quote ?? quote })}
      aria-label={t(m.citation.open, { label: citation.label })}
      className={cn(
        "inline-flex min-h-6 max-w-[16rem] items-center gap-1 rounded-[4px] border border-line bg-surface px-1.5 text-micro text-info",
        "hover:border-info/50 hover:bg-info-surface pointer-coarse:min-h-8",
        className,
      )}
    >
      <FileText aria-hidden className="size-3 shrink-0" />
      <span className="truncate">{citation.label}</span>
    </button>
  );
}
