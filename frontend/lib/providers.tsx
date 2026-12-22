"use client";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { ToastProvider, ToastViewport } from "@/components/ui/Toast";
import { TooltipProvider } from "@/components/ui/Tooltip";
import { ApiError } from "@/lib/api/client";
import type { Locale } from "@/lib/i18n/config";
import { I18nProvider } from "@/lib/i18n/client";
import type { Messages } from "@/lib/i18n/messages/en";
import { OfflineProvider } from "@/lib/offline/provider";
import { RegisterServiceWorker } from "@/lib/offline/register-sw";

export function Providers({
  locale,
  messages,
  children,
}: {
  locale: Locale;
  messages: Messages;
  children: React.ReactNode;
}) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            staleTime: 30_000,
            refetchOnWindowFocus: false,
            refetchOnReconnect: true,
            networkMode: "online",
            // Never retry a 4xx: missing endpoints and auth errors are answers.
            retry: (count, error) =>
              !(error instanceof ApiError && error.status >= 400 && error.status < 500) && count < 1,
          },
          mutations: { networkMode: "always" },
        },
      }),
  );
  return (
    <QueryClientProvider client={queryClient}>
      <I18nProvider locale={locale} messages={messages}>
        <TooltipProvider delay={400}>
          <ToastProvider>
            <OfflineProvider>{children}</OfflineProvider>
            <ToastViewport />
            <RegisterServiceWorker />
          </ToastProvider>
        </TooltipProvider>
      </I18nProvider>
    </QueryClientProvider>
  );
}
