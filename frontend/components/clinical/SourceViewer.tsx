"use client";

import { useQuery } from "@tanstack/react-query";
import { ExternalLink } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { Sheet } from "@/components/ui/Sheet";
import { Skeleton, SkeletonText } from "@/components/ui/Skeleton";
import { QueryErrorState } from "@/components/ui/States";
import { StatusTag } from "@/components/ui/StatusTag";
import { getDocumentFile } from "@/lib/api/documents";
import { ApiError } from "@/lib/api/client";
import type { Citation } from "@/lib/api/types";
import { formatDate } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";
import { useDocument } from "@/lib/queries";

/**
 * Source viewer: a non-modal side sheet so the snapshot stays readable while
 * the doctor checks the original. Shows the uploaded page (image or PDF, at
 * the cited page when the citation names one) and the text read from it,
 * with the cited value highlighted where the text matches.
 */

export interface SourceRequest {
  citation: Citation;
  /** The claim being checked; used to highlight matching text. */
  quote?: string;
}

const SourceContext = createContext<((req: SourceRequest) => void) | null>(null);

export function useOpenSource() {
  return useContext(SourceContext);
}

export function SourceViewerProvider({ children }: { children: React.ReactNode }) {
  const [req, setReq] = useState<SourceRequest | null>(null);
  const [open, setOpen] = useState(false);
  const openSource = useCallback((r: SourceRequest) => {
    setReq(r);
    setOpen(true);
  }, []);
  return (
    <SourceContext.Provider value={openSource}>
      {children}
      <SourceSheet request={req} open={open} onOpenChange={setOpen} />
    </SourceContext.Provider>
  );
}

/** "p.2", "page 2", "pg 2" in a citation label. */
export function pageFromLabel(label: string): number | null {
  const m = /\b(?:p|pg|page)\.?\s*(\d{1,3})\b/i.exec(label);
  return m ? Number(m[1]) : null;
}

/** Tokens worth matching: numbers with decimals or units, and longer words. */
export function quoteTokens(quote: string): string[] {
  const nums = quote.match(/\d+(?:\.\d+)?(?:\/\d+)?/g) ?? [];
  const words = (quote.match(/[A-Za-z][A-Za-z0-9-]{4,}/g) ?? []).map((w) => w.toLowerCase());
  return Array.from(new Set([...nums.filter((n) => !/^(19|20)\d{2}$/.test(n)), ...words]));
}

/** Lines of the extracted text that best match the quote (score >= 2). */
export function matchLines(text: string, quote: string | undefined): Set<number> {
  const hits = new Set<number>();
  if (!quote) return hits;
  const tokens = quoteTokens(quote);
  if (tokens.length === 0) return hits;
  text.split("\n").forEach((line, i) => {
    const lower = line.toLowerCase();
    let score = 0;
    for (const t of tokens) {
      if (/\d/.test(t) ? new RegExp(`(^|[^\\d.])${t.replace(/\./g, "\\.")}([^\\d]|$)`).test(line) : lower.includes(t)) {
        score += /\d/.test(t) ? 2 : 1;
      }
    }
    if (score >= 2) hits.add(i);
  });
  return hits;
}

function SourceSheet({
  request,
  open,
  onOpenChange,
}: {
  request: SourceRequest | null;
  open: boolean;
  onOpenChange: (o: boolean) => void;
}) {
  const { m, t, tag } = useI18n();
  const docId = request?.citation.document_id ?? null;
  const doc = useDocument(open ? docId : null);
  const file = useQuery({
    queryKey: ["document-file", docId],
    queryFn: ({ signal }) => getDocumentFile(docId as string, signal),
    enabled: open && !!docId,
    retry: false,
    staleTime: 5 * 60_000,
    gcTime: 60_000,
  });
  const page = request ? pageFromLabel(request.citation.label) : null;
  const url = useMemo(() => (file.data ? URL.createObjectURL(file.data.blob) : null), [file.data]);
  useEffect(() => () => {
    if (url) URL.revokeObjectURL(url);
  }, [url]);

  const lines = useMemo(() => (doc.data?.extracted_text ?? "").split("\n"), [doc.data?.extracted_text]);
  const hits = useMemo(
    () => matchLines(doc.data?.extracted_text ?? "", request?.quote),
    [doc.data?.extracted_text, request?.quote],
  );
  const preRef = useRef<HTMLPreElement>(null);
  useEffect(() => {
    preRef.current?.querySelector("mark")?.scrollIntoView({ block: "center" });
  }, [hits]);

  const fileMissing = file.error instanceof ApiError && (file.error.isMissingEndpoint || file.error.status === 404);
  const isPdf = file.data?.contentType.includes("pdf");

  return (
    <Sheet
      open={open}
      onOpenChange={onOpenChange}
      title={request?.citation.label ?? m.citation.viewerTitle}
      description={
        doc.data
          ? `${m.documents.types[doc.data.doc_type]} · ${formatDate(doc.data.created_at, tag)}${page ? ` · ${t(m.citation.page, { page })}` : ""}`
          : m.citation.viewerTitle
      }
    >
      <div className="flex flex-col gap-4 p-5">
        {file.isPending && open ? <Skeleton className="aspect-[3/4] w-full" /> : null}
        {url && file.data ? (
          <figure className="flex flex-col gap-2">
            {isPdf ? (
              <object
                data={`${url}${page ? `#page=${page}` : ""}`}
                type="application/pdf"
                className="h-[70vh] w-full rounded-control border border-line"
                aria-label={request?.citation.label}
              />
            ) : (
              // eslint-disable-next-line @next/next/no-img-element
              <img
                src={url}
                alt={request?.citation.label ?? ""}
                className="w-full rounded-control border border-line bg-sunken object-contain"
              />
            )}
            <a href={url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 self-start text-label text-primary underline underline-offset-2">
              {m.citation.openFull}
              <ExternalLink aria-hidden className="size-3.5" />
            </a>
          </figure>
        ) : null}
        {fileMissing ? (
          <StatusTag tone="neutral" icon="none" className="h-auto py-1 whitespace-normal">
            {m.citation.unavailable}
          </StatusTag>
        ) : null}

        <section aria-labelledby="extracted-heading" className="flex flex-col gap-2">
          <h3 id="extracted-heading" className="text-h3">
            {m.verify.extractedText}
          </h3>
          {doc.isPending ? <SkeletonText lines={8} /> : null}
          {doc.error ? <QueryErrorState error={doc.error} onRetry={() => void doc.refetch()} /> : null}
          {doc.data && !doc.data.extracted_text ? <p className="text-dense text-ink-3">{m.citation.noText}</p> : null}
          {doc.data?.extracted_text ? (
            <>
              {hits.size > 0 ? <p className="text-micro text-ink-3">{m.citation.highlightNote}</p> : null}
              <pre ref={preRef} className="max-h-[60vh] overflow-auto rounded-control border border-line bg-sunken p-3 font-mono text-[0.8125rem] leading-relaxed whitespace-pre-wrap text-ink">
                {lines.map((line, i) => {
                  if (!hits.has(i)) return <span key={i}>{line}{"\n"}</span>;
                  return (
                    <mark key={i} className="rounded-[2px] bg-warning-fill/45 text-ink outline outline-1 outline-warning">
                      {line}
                      {"\n"}
                    </mark>
                  );
                })}
              </pre>
            </>
          ) : null}
        </section>
      </div>
    </Sheet>
  );
}
