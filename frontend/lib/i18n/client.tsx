"use client";

import { useRouter } from "next/navigation";
import { createContext, useCallback, useContext, useMemo, useTransition } from "react";
import { intlLocale, LOCALE_COOKIE, type Locale } from "./config";
import { interpolate, plural } from "./interpolate";
import type { Messages } from "./messages/en";

type I18nValue = {
  locale: Locale;
  /** BCP 47 tag for Intl formatters. */
  tag: string;
  m: Messages;
  t: typeof interpolate;
  p: (count: number, forms: string, values?: Record<string, string | number>) => string;
  setLocale: (next: Locale) => void;
  switching: boolean;
};

const I18nContext = createContext<I18nValue | null>(null);

export function I18nProvider({
  locale,
  messages,
  children,
}: {
  locale: Locale;
  messages: Messages;
  children: React.ReactNode;
}) {
  const router = useRouter();
  const [switching, startTransition] = useTransition();

  const setLocale = useCallback(
    (next: Locale) => {
      // One year; not PHI. The server reads it to choose the dictionary and
      // <html lang>, so the page re-renders in the new language in place.
      document.cookie = `${LOCALE_COOKIE}=${next}; Path=/; Max-Age=31536000; SameSite=Lax`;
      startTransition(() => router.refresh());
    },
    [router],
  );

  const value = useMemo<I18nValue>(() => {
    const tag = intlLocale[locale];
    return {
      locale,
      tag,
      m: messages,
      t: interpolate,
      p: (count, forms, values) => plural(tag, count, forms, values),
      setLocale,
      switching,
    };
  }, [locale, messages, setLocale, switching]);

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nValue {
  const ctx = useContext(I18nContext);
  if (!ctx) throw new Error("useI18n must be used inside I18nProvider");
  return ctx;
}
