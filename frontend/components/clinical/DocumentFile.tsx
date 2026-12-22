"use client";

import { useQuery } from "@tanstack/react-query";
import { ExternalLink, ZoomIn, ZoomOut } from "lucide-react";
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import { Skeleton } from "@/components/ui/Skeleton";
import { ApiError } from "@/lib/api/client";
import { getDocumentFile } from "@/lib/api/documents";
import { useI18n } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";

/**
 * The original upload, fetched with the session cookie as a blob (the
 * endpoint sends `Cache-Control: no-store`; the object URL lives only while
 * this component is mounted). Images get a highlight over the cited region
 * when the item carries a normalised bbox; PDFs open at the cited page.
 */
export function DocumentFile({
  documentId,
  page,
  bbox,
  label,
  className,
}: {
  documentId: string;
  page: number | null;
  bbox: [number, number, number, number] | null;
  label: string;
  className?: string;
}) {
  const { m, t } = useI18n();
  const file = useQuery({
    queryKey: ["document-file", documentId],
    queryFn: ({ signal }) => getDocumentFile(documentId, signal),
    retry: (count, err) => !(err instanceof ApiError && err.status < 500) && count < 1,
    staleTime: 5 * 60_000,
    gcTime: 60_000,
  });
  const url = useMemo(() => (file.data ? URL.createObjectURL(file.data.blob) : null), [file.data]);
  useEffect(
    () => () => {
      if (url) URL.revokeObjectURL(url);
    },
    [url],
  );
  const noPdfViewer = useSyncExternalStore(noopSubscribe, readNoPdfViewer, () => false);
  const [zoom, setZoom] = useState(1);
  const markRef = useRef<HTMLDivElement>(null);
  const validBox = bbox && bbox.length === 4 && bbox.every((n) => Number.isFinite(n) && n >= 0 && n <= 1) && bbox[2] > bbox[0] && bbox[3] > bbox[1];
  useEffect(() => {
    markRef.current?.scrollIntoView({ block: "center", inline: "center", behavior: "smooth" });
  }, [bbox, zoom, url]);

  if (file.isPending) return <Skeleton className={cn("aspect-[3/4] w-full max-w-xl", className)} />;
  if (file.error) {
    const missing = file.error instanceof ApiError && (file.error.status === 404 || file.error.isMissingEndpoint);
    return (
      <p className="rounded-card border border-line bg-sunken px-3 py-2 text-dense text-ink-2">
        {missing ? m.citation.unavailable : m.citation.loadFailed}
      </p>
    );
  }
  if (!url || !file.data) return null;
  const isPdf = file.data.contentType.includes("pdf");
  const isImage = file.data.contentType.startsWith("image/");

  return (
    <figure className={cn("flex flex-col gap-2", className)} data-testid="document-file">
      {isPdf && noPdfViewer ? (
        <p className="rounded-card border border-line bg-sunken px-3 py-3 text-dense text-ink-2" data-testid="pdf-no-viewer">
          {m.citation.pdfFallback}
        </p>
      ) : isPdf ? (
        <object
          data={`${url}${page ? `#page=${page}` : ""}`}
          type="application/pdf"
          className="h-[70vh] w-full rounded-card border border-line"
          aria-label={label}
        >
          <p className="p-3 text-dense">{m.citation.pdfFallback}</p>
        </object>
      ) : isImage ? (
        // Focusable so keyboard users can scroll a zoomed page.
        <div
          tabIndex={0}
          role="region"
          aria-label={label}
          className="max-h-[70vh] overflow-auto rounded-card border border-line bg-sunken focus-visible:outline-2 focus-visible:outline-focus"
        >
          <div className="relative" style={{ width: `${zoom * 100}%` }}>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={url} alt={label} className="block h-auto w-full" />
            {validBox ? (
              <div
                ref={markRef}
                data-testid="citation-box"
                aria-hidden
                className="pointer-events-none absolute rounded-[2px] outline-2 outline-offset-2 outline-warning [background:color-mix(in_srgb,var(--warning-fill)_28%,transparent)]"
                style={{
                  left: `${bbox[0] * 100}%`,
                  top: `${bbox[1] * 100}%`,
                  width: `${(bbox[2] - bbox[0]) * 100}%`,
                  height: `${(bbox[3] - bbox[1]) * 100}%`,
                }}
              />
            ) : null}
          </div>
        </div>
      ) : (
        <p className="text-dense text-ink-2">{m.citation.notPreviewable}</p>
      )}
      <figcaption className="flex flex-wrap items-center gap-x-4 gap-y-1 text-micro text-ink-3">
        {page ? <span>{t(m.citation.page, { page })}</span> : null}
        {isImage && validBox ? <span>{m.citation.boxNote}</span> : null}
        {isPdf && validBox ? <span>{m.citation.pdfBoxNote}</span> : null}
        {isImage ? (
          <span className="flex items-center gap-1">
            <button
              type="button"
              className="inline-flex size-8 items-center justify-center rounded-control hover:bg-sunken disabled:opacity-40"
              onClick={() => setZoom((z) => Math.max(1, z / 1.5))}
              disabled={zoom <= 1}
              aria-label={m.citation.zoomOut}
            >
              <ZoomOut aria-hidden className="size-4" />
            </button>
            <span className="tabular w-10 text-center">{Math.round(zoom * 100)}%</span>
            <button
              type="button"
              className="inline-flex size-8 items-center justify-center rounded-control hover:bg-sunken disabled:opacity-40"
              onClick={() => setZoom((z) => Math.min(4, z * 1.5))}
              disabled={zoom >= 4}
              aria-label={m.citation.zoomIn}
            >
              <ZoomIn aria-hidden className="size-4" />
            </button>
          </span>
        ) : null}
        <a href={url} target="_blank" rel="noreferrer" className="ml-auto inline-flex items-center gap-1 text-label text-primary underline underline-offset-2">
          {m.citation.openFull}
          <ExternalLink aria-hidden className="size-3.5" />
        </a>
      </figcaption>
    </figure>
  );
}

const noopSubscribe = () => () => {};
/**
 * `navigator.pdfViewerEnabled` is false where the browser cannot show a PDF
 * inline (for example headless or some mobile browsers). Only an explicit
 * false hides the embed; an older browser without the property keeps it.
 */
function readNoPdfViewer(): boolean {
  return typeof navigator !== "undefined" && (navigator as Navigator & { pdfViewerEnabled?: boolean }).pdfViewerEnabled === false;
}
