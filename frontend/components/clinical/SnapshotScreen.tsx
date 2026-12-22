"use client";

import { useSearchParams } from "next/navigation";
import { SkeletonText } from "@/components/ui/Skeleton";
import { QueryErrorState } from "@/components/ui/States";
import { usePatient } from "@/lib/queries";
import { Snapshot } from "./Snapshot";

export function SnapshotScreen({ id }: { id: string }) {
  const patient = usePatient(id);
  const visitId = useSearchParams().get("visit");
  if (patient.isPending) {
    return (
      <div className="mx-auto max-w-[90rem] p-6">
        <SkeletonText lines={6} />
      </div>
    );
  }
  if (patient.error) {
    return (
      <div className="mx-auto max-w-[90rem] p-6">
        <QueryErrorState error={patient.error} onRetry={() => void patient.refetch()} />
      </div>
    );
  }
  return <Snapshot patient={patient.data} visitId={visitId} />;
}
