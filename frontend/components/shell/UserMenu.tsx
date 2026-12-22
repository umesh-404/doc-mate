"use client";

import { Menu } from "@base-ui/react/menu";
import { Check, ChevronDown, CircleUser, Keyboard, KeyRound, LogOut, ShieldCheck } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { ConfirmDialog } from "@/components/ui/ConfirmDialog";
import { useI18n } from "@/lib/i18n/client";
import { useSession } from "@/lib/session";
import { applyTheme, readThemePref, type ThemePref } from "@/lib/theme";

const itemCls =
  "flex min-h-target cursor-default items-center gap-2.5 px-3 py-2 text-dense text-ink outline-none data-highlighted:bg-primary-wash [&_svg]:size-4 [&_svg]:text-ink-2";

export function UserMenu({ onShowShortcuts }: { onShowShortcuts: () => void }) {
  const { user, signOut, pendingWrites } = useSession();
  const { m, p } = useI18n();
  const router = useRouter();
  const [theme, setTheme] = useState<ThemePref>(() => readThemePref());
  const [confirm, setConfirm] = useState<{ pending: number } | null>(null);
  const [busy, setBusy] = useState(false);

  const askSignOut = async () => {
    setConfirm({ pending: await pendingWrites() });
  };

  return (
    <>
      <Menu.Root>
        <Menu.Trigger
          className="inline-flex h-8 max-w-[14rem] items-center gap-1.5 rounded-control px-2 text-label text-ink-2 hover:bg-sunken hover:text-ink data-popup-open:bg-sunken pointer-coarse:h-10"
          aria-label={`${m.header.userMenu}: ${user.full_name ?? user.email}`}
        >
          <CircleUser aria-hidden className="size-4 shrink-0" />
          <span className="truncate max-md:hidden">{user.full_name ?? user.email}</span>
          <ChevronDown aria-hidden className="size-3.5 shrink-0" />
        </Menu.Trigger>
        <Menu.Portal>
          <Menu.Positioner sideOffset={4} align="end" className="z-50">
            <Menu.Popup className="min-w-60 rounded-control border border-line bg-surface py-1 shadow-overlay outline-none">
              <div className="border-b border-line px-3 pt-1.5 pb-2">
                <p className="text-dense font-medium text-ink">{user.full_name ?? user.email}</p>
                <p className="text-micro text-ink-3">
                  {m.roles[user.role]} · <span lang="en">{user.email}</span>
                </p>
              </div>
              <Menu.Group className="border-b border-line py-1">
                <Menu.GroupLabel className="px-3 pt-1 pb-0.5 text-micro text-ink-3">{m.header.theme}</Menu.GroupLabel>
                <Menu.RadioGroup
                  value={theme}
                  onValueChange={(v) => {
                    applyTheme(v as ThemePref);
                    setTheme(v as ThemePref);
                  }}
                >
                  {(["light", "dark", "system"] as const).map((t) => (
                    <Menu.RadioItem key={t} value={t} closeOnClick={false} className={itemCls}>
                      <span className="flex w-4 justify-center">
                        <Menu.RadioItemIndicator>
                          <Check aria-hidden />
                        </Menu.RadioItemIndicator>
                      </span>
                      {t === "light" ? m.header.themeLight : t === "dark" ? m.header.themeDark : m.header.themeSystem}
                    </Menu.RadioItem>
                  ))}
                </Menu.RadioGroup>
              </Menu.Group>
              <Menu.Item className={itemCls} onClick={onShowShortcuts}>
                <Keyboard aria-hidden />
                {m.header.shortcuts}
              </Menu.Item>
              <Menu.Item className={itemCls} onClick={() => router.push("/account/password")}>
                <KeyRound aria-hidden />
                {m.header.changePassword}
              </Menu.Item>
              {!user.mfa_enabled ? (
                <Menu.Item className={itemCls} onClick={() => router.push("/account/mfa")}>
                  <ShieldCheck aria-hidden />
                  {m.header.setUpMfa}
                </Menu.Item>
              ) : null}
              <Menu.Item className={itemCls} onClick={() => void askSignOut()}>
                <LogOut aria-hidden />
                {m.header.signOut}
              </Menu.Item>
            </Menu.Popup>
          </Menu.Positioner>
        </Menu.Portal>
      </Menu.Root>
      <ConfirmDialog
        open={confirm !== null}
        onOpenChange={(o) => !o && setConfirm(null)}
        title={m.auth.signOutTitle}
        body={confirm && confirm.pending > 0 ? p(confirm.pending, m.auth.signOutPending) : m.auth.signOutPlain}
        confirmLabel={confirm && confirm.pending > 0 ? m.auth.signOutConfirm : m.header.signOut}
        destructive={Boolean(confirm && confirm.pending > 0)}
        busy={busy}
        onConfirm={async () => {
          setBusy(true);
          await signOut();
        }}
      />
    </>
  );
}
