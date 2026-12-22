"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowLeft } from "lucide-react";
import Link from "next/link";
import { VisitActions } from "@/components/screens/QueueView";
import { TokenLabel, VisitStatusTag } from "@/components/screens/Visits";
import { getVisit } from "@/lib/api/platform";
import { formatTime } from "@/lib/format";
import { useI18n } from "@/lib/i18n/client";

/**
 * The visit the doctor opened this snapshot from: token, status and the next
 * step (start or finish the consult) without going back to the worklist.
 */
export function VisitBar({ visitId }: { visitId: string }) {
  const { m, t, tag } = useI18n();
  const visit = useQuery({ queryKey: ["visit", visitId], queryFn: () => getVisit(visitId) });
  if (!visit.data) return null;
  const v = visit.data;
  return (
    <div className="flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line pb-3" data-print-hide data-testid="visit-bar">
      <Link href="/doctor" className="inline-flex items-center gap-1 text-label text-ink-2 underline-offset-2 hover:underline">
        <ArrowLeft aria-hidden className="size-4" />
        {m.queue.worklist}
      </Link>
      <span className="flex items-center gap-2">
        <span className="text-label text-ink-3">{m.visit.token}</span>
        <TokenLabel label={v.token_label} />
      </span>
      <VisitStatusTag status={v.status} />
      {v.complaint ? <span className="max-w-[28rem] truncate text-dense text-ink-2">{v.complaint}</span> : null}
      <span className="text-micro text-ink-3">{t(m.visit.checkedIn, { time: formatTime(v.checked_in_at, tag) })}</span>
      <span className="ml-auto">
        <VisitActions
          visitId={v.id}
          status={v.status}
          moves={["in_consult", "done"]}
          primary={v.status === "in_consult" ? "done" : "in_consult"}
          label={v.token_label}
          onMoved={() => void visit.refetch()}
        />
      </span>
    </div>
  );
}
