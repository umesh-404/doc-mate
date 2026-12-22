"use client";

import { useQuery } from "@tanstack/react-query";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Skeleton } from "@/components/ui/Skeleton";
import { me } from "@/lib/api/auth";
import type { Role, SessionUser } from "@/lib/api/types";
import { homeFor, SessionProvider } from "@/lib/session";
import { useShortcuts } from "@/lib/shortcuts";
import { AppHeader } from "./AppHeader";
import { IdleWarning, LockDialog } from "./LockDialog";
import { ShortcutsDialog } from "./ShortcutsDialog";

function roleAllowed(role: Role, pathname: string): boolean {
  if (pathname.startsWith("/account")) return true;
  if (pathname.startsWith("/admin")) return role === "admin";
  if (pathname.startsWith("/doctor")) return role === "doctor";
  if (pathname.startsWith("/reception")) return role === "reception";
  return true;
}

/**
 * Authenticated app frame. The server layout has already checked the session
 * when it could reach the API; otherwise (`initialUser` null) the client
 * resolves it here before rendering anything patient-related.
 */
export function AppShell({
  initialUser,
  hospital,
  children,
}: {
  initialUser: SessionUser | null;
  hospital: string | null;
  children: React.ReactNode;
}) {
  const router = useRouter();
  const pathname = usePathname() ?? "";
  const session = useQuery({
    queryKey: ["session"],
    queryFn: me,
    enabled: initialUser === null,
    retry: false,
    staleTime: Infinity,
  });
  const user = initialUser ?? session.data ?? null;

  useEffect(() => {
    if (initialUser === null && session.isError) {
      router.replace(`/login?next=${encodeURIComponent(pathname)}`);
    }
  }, [initialUser, session.isError, router, pathname]);

  useEffect(() => {
    if (user && !roleAllowed(user.role, pathname)) router.replace(homeFor(user.role));
    if (user?.must_change_password && !pathname.startsWith("/account/password")) {
      router.replace("/account/password?forced=1");
    }
  }, [user, pathname, router]);

  if (!user) {
    return (
      <div aria-busy="true">
        <div className="h-header border-b border-line bg-surface" />
        <div className="mx-auto flex max-w-6xl flex-col gap-3 p-6">
          <Skeleton className="h-7 w-64" />
          <Skeleton className="h-4 w-96 max-w-full" />
        </div>
      </div>
    );
  }

  return (
    <SessionProvider initialUser={user}>
      <Frame user={user} hospital={hospital}>
        {children}
      </Frame>
    </SessionProvider>
  );
}

function Frame({ user, hospital, children }: { user: SessionUser; hospital: string | null; children: React.ReactNode }) {
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  useShortcuts({ "?": () => setShortcutsOpen(true) });
  return (
    <>
      <AppHeader role={user.role} hospital={hospital} onShowShortcuts={() => setShortcutsOpen(true)} />
      <main id="main" tabIndex={-1} className="outline-none">
        {children}
      </main>
      <ShortcutsDialog open={shortcutsOpen} onOpenChange={setShortcutsOpen} />
      <IdleWarning />
      <LockDialog />
    </>
  );
}
