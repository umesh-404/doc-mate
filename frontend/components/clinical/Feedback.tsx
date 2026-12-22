"use client";

import { Check, MessageSquareText } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Textarea } from "@/components/ui/Field";
import { Popover } from "@/components/ui/Popover";
import { Segmented } from "@/components/ui/Segmented";
import { ApiError } from "@/lib/api/client";
import { FEEDBACK_KINDS, type FeedbackKind } from "@/lib/api/summary";
import { useI18n } from "@/lib/i18n/client";
import { useSummaryFeedback } from "@/lib/queries";
import { cn } from "@/lib/utils";

/**
 * Doctor feedback on one summary line (or, with itemIndex null, on a whole
 * section: "something is missing"). A quiet control at the end of the line;
 * it never interrupts reading. Sent to `POST /summaries/{id}/feedback`.
 */
export function FeedbackControl({
  summaryId,
  sectionKey,
  itemIndex,
  lineText,
  variant = "line",
}: {
  summaryId: string | undefined;
  sectionKey: string;
  itemIndex: number | null;
  lineText?: string;
  variant?: "line" | "section";
}) {
  const { m } = useI18n();
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState<FeedbackKind | null>(variant === "section" ? "missing" : null);
  const [note, setNote] = useState("");
  const [sent, setSent] = useState<FeedbackKind | null>(null);
  const [tried, setTried] = useState(false);
  const send = useSummaryFeedback(summaryId);
  if (!summaryId) return null;

  if (sent) {
    return (
      <span className="inline-flex items-center gap-1 text-micro text-ink-3" role="status">
        <Check aria-hidden className="size-3.5" />
        {m.feedback.sent}: {m.feedback.kinds[sent]}
      </span>
    );
  }

  const kinds = variant === "section" ? (["missing"] as FeedbackKind[]) : FEEDBACK_KINDS;
  const trigger =
    variant === "section" ? (
      <button type="button" className="self-start text-label text-ink-2 underline decoration-line underline-offset-2 hover:text-ink">
        {m.feedback.sectionMissing}
      </button>
    ) : (
      <button
        type="button"
        aria-label={lineText ? `${m.feedback.onLine}: ${lineText.slice(0, 80)}` : m.feedback.onLine}
        className={cn(
          "inline-flex size-7 items-center justify-center rounded-control text-ink-3 hover:bg-sunken hover:text-ink pointer-coarse:size-9",
          "data-popup-open:bg-sunken data-popup-open:text-ink",
        )}
        data-testid="feedback-trigger"
      >
        <MessageSquareText aria-hidden className="size-4" />
      </button>
    );

  return (
    <Popover open={open} onOpenChange={setOpen} trigger={trigger} title={variant === "section" ? m.feedback.sectionTitle : m.feedback.title}>
      <form
        noValidate
        className="flex flex-col gap-3"
        onSubmit={async (e) => {
          e.preventDefault();
          setTried(true);
          if (!kind) return;
          try {
            await send.mutateAsync({ section_key: sectionKey, item_index: itemIndex, kind, note: note.trim() || null });
            setSent(kind);
            setOpen(false);
          } catch {
            /* shown below */
          }
        }}
      >
        {lineText ? <p className="line-clamp-2 text-micro text-ink-3">{lineText}</p> : null}
        {kinds.length > 1 ? (
          <Field label={m.feedback.kindLabel} error={tried && !kind ? m.common.required : null} required>
            <Segmented<FeedbackKind>
              value={kind}
              onValueChange={setKind}
              vertical
              options={kinds.map((k) => ({ value: k, label: m.feedback.kinds[k] }))}
            />
          </Field>
        ) : null}
        <Field label={m.feedback.note} hint={m.feedback.noteHint}>
          <Textarea value={note} onChange={(e) => setNote(e.target.value.slice(0, 500))} rows={2} maxLength={500} />
        </Field>
        {send.error ? (
          <p role="alert" className="text-label text-critical">
            {send.error instanceof ApiError && send.error.isNetwork ? m.feedback.offline : m.feedback.failed}
          </p>
        ) : null}
        <div className="flex justify-end gap-2">
          <Button size="sm" onClick={() => setOpen(false)}>
            {m.common.cancel}
          </Button>
          <Button size="sm" type="submit" variant="primary" busy={send.isPending}>
            {m.feedback.send}
          </Button>
        </div>
      </form>
    </Popover>
  );
}
