import "server-only";
import { cookies } from "next/headers";
import { defaultLocale, isLocale, LOCALE_COOKIE, type Locale } from "./config";
import type { Messages } from "./messages/en";

export async function getLocale(): Promise<Locale> {
  const store = await cookies();
  const value = store.get(LOCALE_COOKIE)?.value;
  return isLocale(value) ? value : defaultLocale;
}

/** Load only the active locale's dictionary; the others never reach the client. */
export async function getMessages(locale: Locale): Promise<Messages> {
  switch (locale) {
    case "hi":
      return (await import("./messages/hi")).default;
    case "ta":
      return (await import("./messages/ta")).default;
    case "te":
      return (await import("./messages/te")).default;
    default:
      return (await import("./messages/en")).default;
  }
}
