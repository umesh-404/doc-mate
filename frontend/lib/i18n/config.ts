/** Locale configuration shared by server and client code. */

export const locales = ["en", "hi", "ta", "te"] as const;
export type Locale = (typeof locales)[number];

export const defaultLocale: Locale = "en";

/** Cookie that carries the UI language (not PHI; read by the root layout). */
export const LOCALE_COOKIE = "dm_locale";

/** Native-script labels for the language switcher. */
export const nativeLabels: Record<Locale, string> = {
  en: "English",
  hi: "हिन्दी",
  ta: "தமிழ்",
  te: "తెలుగు",
};

/** Short native labels for the compact header switcher. */
export const shortLabels: Record<Locale, string> = {
  en: "EN",
  hi: "हि",
  ta: "த",
  te: "తె",
};

/**
 * BCP 47 tags for Intl formatting. Numerals are forced to Western digits
 * (`-u-nu-latn`): Indian lab reports, prescriptions and UHIDs are printed with
 * Western digits, so matching them avoids transcription errors. Month names
 * are still localised.
 */
export const intlLocale: Record<Locale, string> = {
  en: "en-IN-u-nu-latn",
  hi: "hi-IN-u-nu-latn",
  ta: "ta-IN-u-nu-latn",
  te: "te-IN-u-nu-latn",
};

export function isLocale(value: unknown): value is Locale {
  return typeof value === "string" && (locales as readonly string[]).includes(value);
}
