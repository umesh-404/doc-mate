import { Suspense } from "react";
import { MfaSetup } from "@/components/screens/MfaSetup";

export default function MfaPage() {
  return (
    <Suspense>
      <MfaSetup />
    </Suspense>
  );
}
