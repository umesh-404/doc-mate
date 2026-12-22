import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { AppShell } from "@/components/shell/AppShell";
import { getServerUser, hospitalName } from "@/lib/server/session";

export default async function AppLayout({ children }: { children: React.ReactNode }) {
  const user = await getServerUser();
  if (user === null) {
    const path = (await headers()).get("x-dm-path") ?? "/";
    redirect(`/login?next=${encodeURIComponent(path)}`);
  }
  return (
    <AppShell initialUser={user === "unknown" ? null : user} hospital={hospitalName()}>
      {children}
    </AppShell>
  );
}
