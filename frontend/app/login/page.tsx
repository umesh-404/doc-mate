import type { Metadata } from "next";
import { Suspense } from "react";
import { LanguageSwitcher } from "@/components/shell/LanguageSwitcher";
import { hospitalName } from "@/lib/server/session";
import { getLocale, getMessages } from "@/lib/i18n/server";
import { LoginForm } from "./LoginForm";

export async function generateMetadata(): Promise<Metadata> {
  const m = await getMessages(await getLocale());
  return { title: m.auth.title };
}

export default async function LoginPage() {
  const m = await getMessages(await getLocale());
  const hospital = hospitalName();
  return (
    <div className="flex min-h-dvh flex-col">
      <header className="flex h-header items-center gap-2 border-b border-line bg-surface px-3 sm:px-4">
        <svg aria-hidden viewBox="0 0 20 20" className="size-5 shrink-0">
          <rect width="20" height="20" rx="4" fill="var(--primary)" />
          <path d="M5 10h3l1.5-3.5 2 7L13 10h2" fill="none" stroke="var(--on-primary)" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        <span className="text-dense font-semibold">{m.app.name}</span>
        <div className="ml-auto">
          <LanguageSwitcher />
        </div>
      </header>
      <main id="main" className="flex flex-1 justify-center px-4 pt-[12vh] pb-12">
        <div className="w-full max-w-[25rem]">
          <p className="text-label text-ink-3">{hospital ?? m.app.hospitalFallback}</p>
          <h1 className="mt-1 text-display">{m.auth.title}</h1>
          <p className="mt-2 text-body text-ink-2">{m.auth.subtitle}</p>
          <div className="mt-8 border-t-2 border-primary pt-6">
            <Suspense>
              <LoginForm />
            </Suspense>
          </div>
        </div>
      </main>
    </div>
  );
}
