import Link from "next/link";
import { buttonClasses } from "@/components/ui/Button";
import { getLocale, getMessages } from "@/lib/i18n/server";

export default async function NotFound() {
  const m = await getMessages(await getLocale());
  return (
    <main id="main" className="mx-auto flex max-w-xl flex-col items-start gap-3 px-4 py-[15vh]">
      <p className="font-mono text-label text-ink-3">404</p>
      <h1 className="text-h1">{m.states.notFoundTitle}</h1>
      <p className="text-body text-ink-2">{m.states.notFoundBody}</p>
      <Link href="/" className={buttonClasses("primary", "md")}>
        {m.states.notFoundAction}
      </Link>
    </main>
  );
}
