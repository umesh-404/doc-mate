import type { Metadata, Viewport } from "next";
import {
  IBM_Plex_Mono,
  IBM_Plex_Sans,
  Noto_Sans_Devanagari,
  Noto_Sans_Tamil,
  Noto_Sans_Telugu,
} from "next/font/google";
import { cookies } from "next/headers";
import { getLocale, getMessages } from "@/lib/i18n/server";
import { Providers } from "@/lib/providers";
import { isThemePref, THEME_COOKIE } from "@/lib/theme";
import "./globals.css";

/*
 * Fonts: IBM Plex Sans (variable, weight axis only) for Latin UI, Plex Mono
 * for IDs and values, Noto Sans for Indic scripts. Only Plex Sans is
 * preloaded. Each Indic face is subset to its own script, so the browser
 * downloads it only when glyphs of that script are on screen (the active UI
 * language, or a patient name written in it).
 */
const plex = IBM_Plex_Sans({
  subsets: ["latin"],
  weight: "variable",
  variable: "--font-plex",
  display: "swap",
});
const plexMono = IBM_Plex_Mono({
  subsets: ["latin"],
  weight: ["400", "600"],
  variable: "--font-plex-mono",
  display: "swap",
  preload: false,
});
const deva = Noto_Sans_Devanagari({
  subsets: ["devanagari"],
  variable: "--font-deva",
  display: "swap",
  preload: false,
});
const tamil = Noto_Sans_Tamil({
  subsets: ["tamil"],
  variable: "--font-tamil",
  display: "swap",
  preload: false,
});
const telugu = Noto_Sans_Telugu({
  subsets: ["telugu"],
  variable: "--font-telugu",
  display: "swap",
  preload: false,
});

export const metadata: Metadata = {
  title: { default: "Doc-mate", template: "%s · Doc-mate" },
  description: "Patient context for OPD reception and doctors, with every fact linked to its source.",
  applicationName: "Doc-mate",
  manifest: "/manifest.webmanifest",
  icons: {
    icon: [
      { url: "/icons/icon.svg", type: "image/svg+xml" },
      { url: "/icons/icon-192.png", sizes: "192x192", type: "image/png" },
    ],
    apple: [{ url: "/icons/apple-touch-icon.png", sizes: "180x180" }],
  },
  robots: { index: false, follow: false },
  formatDetection: { telephone: false },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  colorScheme: "light dark",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f7f5f0" },
    { media: "(prefers-color-scheme: dark)", color: "#111315" },
  ],
};

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const locale = await getLocale();
  const messages = await getMessages(locale);
  const themeValue = (await cookies()).get(THEME_COOKIE)?.value;
  const theme = isThemePref(themeValue) && themeValue !== "system" ? themeValue : undefined;
  const fonts = [plex.variable, plexMono.variable, deva.variable, tamil.variable, telugu.variable].join(" ");

  return (
    <html lang={locale} data-theme={theme} className={fonts} suppressHydrationWarning>
      <body className="min-h-dvh bg-paper text-ink">
        <a
          href="#main"
          className="sr-only focus:not-sr-only focus:fixed focus:top-2 focus:left-2 focus:z-[100] focus:rounded-control focus:bg-primary focus:px-4 focus:py-2 focus:text-on-primary"
        >
          {messages.app.skipToContent}
        </a>
        <Providers locale={locale} messages={messages}>
          {children}
        </Providers>
      </body>
    </html>
  );
}
