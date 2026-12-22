"use client";

import { useEffect } from "react";
import { Button } from "@/components/ui/Button";
import { ErrorState } from "@/components/ui/States";
import { useI18n } from "@/lib/i18n/client";

export default function RouteError({ error, reset }: { error: Error & { digest?: string }; reset: () => void }) {
  const { m } = useI18n();
  useEffect(() => {
    console.error(error);
  }, [error]);
  return (
    <div className="mx-auto flex max-w-2xl flex-col gap-4 px-4 py-12">
      <ErrorState
        what={m.states.crashTitle}
        safe={m.states.crashSafe}
        action={m.states.crashAction}
        reference={error.digest}
      />
      <div>
        <Button variant="primary" onClick={reset}>
          {m.states.reload}
        </Button>
      </div>
    </div>
  );
}
