"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import type { Role } from "@/lib/api/types";
import { useI18n } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";
import { ContextSwitcher } from "./ContextSwitcher";
import { HelpPopover } from "./HelpPopover";
import { LanguageSwitcher } from "./LanguageSwitcher";
import { SyncStatus } from "./SyncStatus";
import { UserMenu } from "./UserMenu";

type NavItem = { href: string; label: string; match: (p: string) => boolean };

function navFor(role: Role, m: ReturnType<typeof useI18n>["m"]): NavItem[] {
  if (role === "doctor") {
    return [
      { href: "/doctor", label: m.header.navWorklist, match: (p) => p === "/doctor" },
      { href: "/doctor/patients", label: m.header.navPatients, match: (p) => p.startsWith("/doctor/patients") },
    ];
  }
  if (role === "admin") {
    return [
      { href: "/admin", label: m.header.navUsers, match: (p) => p === "/admin" },
      { href: "/admin/facilities", label: m.header.navFacilities, match: (p) => p.startsWith("/admin/facilities") },
      { href: "/admin/feedback", label: m.header.navFeedback, match: (p) => p.startsWith("/admin/feedback") },
      { href: "/admin/data-requests", label: m.header.navDataRequests, match: (p) => p.startsWith("/admin/data-requests") },
      { href: "/admin/incidents", label: m.header.navIncidents, match: (p) => p.startsWith("/admin/incidents") },
      { href: "/admin/audit", label: m.header.navAudit, match: (p) => p.startsWith("/admin/audit") },
    ];
  }
  return [
    { href: "/reception", label: m.header.navQueue, match: (p) => p === "/reception" },
    { href: "/reception/verify", label: m.header.navVerify, match: (p) => p.startsWith("/reception/verify") },
    {
      href: "/reception/patients",
      label: m.header.navPatients,
      match: (p) => p.startsWith("/reception/patients") && !p.endsWith("/new"),
    },
    { href: "/reception/patients/new", label: m.header.navNewPatient, match: (p) => p.endsWith("/new") },
  ];
}

/**
 * 40px header: where am I (hospital, role), where can I go, and the four
 * constant utilities (sync, language, help, account) in the same place on
 * every screen. Primary nav moves to its own strip on narrow screens.
 */
export function AppHeader({
  role,
  hospital,
  setup = false,
  onShowShortcuts,
}: {
  role: Role;
  hospital: string | null;
  /** Setup mode: no navigation or context, only account utilities. */
  setup?: boolean;
  onShowShortcuts: () => void;
}) {
  const { m } = useI18n();
  const pathname = usePathname() ?? "";
  const nav = setup ? [] : navFor(role, m);
  const links = (cls: string) =>
    nav.map((item) => {
      const active = item.match(pathname);
      return (
        <Link
          key={item.href}
          href={item.href}
          aria-current={active ? "page" : undefined}
          className={cn(
            cls,
            "relative inline-flex items-center whitespace-nowrap text-dense text-ink-2 hover:text-ink",
            active && "font-medium text-ink after:absolute after:inset-x-2 after:bottom-0 after:h-0.5 after:bg-primary",
          )}
        >
          {item.label}
        </Link>
      );
    });

  return (
    <header data-print-hide className="sticky top-0 z-30 border-b border-line bg-surface">
      <div className="flex h-header items-center gap-2 px-3 sm:px-4">
        <Link href="/" className="flex min-w-0 shrink items-center gap-2 pr-1" aria-label="Doc-mate home">
          <svg aria-hidden viewBox="0 0 20 20" className="size-5 shrink-0">
            <rect width="20" height="20" rx="4" fill="var(--primary)" />
            <path d="M5 10h3l1.5-3.5 2 7L13 10h2" fill="none" stroke="var(--on-primary)" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span className="text-dense font-semibold whitespace-nowrap text-ink max-[380px]:sr-only">{m.app.name}</span>
        </Link>
        <span aria-hidden className="h-4 w-px shrink-0 bg-line max-sm:hidden" />
        {setup ? (
          <p className="flex min-w-0 shrink items-baseline gap-1.5 text-label max-sm:hidden">
            <span className="truncate text-ink-2">{hospital ?? m.app.hospitalFallback}</span>
            <span className="shrink-0 text-ink-3">· {m.roles[role]}</span>
          </p>
        ) : (
          <div className="flex min-w-0 shrink items-center gap-1.5 max-sm:hidden">
            <ContextSwitcher />
            <span className="shrink-0 text-label text-ink-3">· {m.roles[role]}</span>
          </div>
        )}
        <nav aria-label="Primary" className="ml-4 hidden h-header items-stretch md:flex">
          {links("h-header px-2")}
        </nav>
        <div className="ml-auto flex shrink-0 items-center gap-0.5">
          <SyncStatus />
          <LanguageSwitcher />
          <HelpPopover />
          <UserMenu onShowShortcuts={onShowShortcuts} />
        </div>
      </div>
      {setup ? null : (
        <div className="flex h-10 items-stretch gap-1 overflow-x-auto border-t border-line px-1 md:hidden">
          <div className="flex shrink-0 items-center px-1 sm:hidden">
            <ContextSwitcher />
          </div>
          <nav aria-label="Primary" className="flex items-stretch gap-1">
            {links("h-10 px-2")}
          </nav>
        </div>
      )}
    </header>
  );
}
