"use client";

import { Lock } from "lucide-react";
import { useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Dialog } from "@/components/ui/Dialog";
import { Field, Input } from "@/components/ui/Field";
import { ApiError } from "@/lib/api/client";
import { useI18n } from "@/lib/i18n/client";
import { useSession } from "@/lib/session";

/**
 * Idle lock and session-expired re-login. Not dismissible. The page behind
 * stays mounted but is covered by an opaque layer (patient data must not be
 * readable on an unattended shared terminal) and made inert by the modal.
 */
export function LockDialog() {
  const { lock, user, unlock, signOut } = useSession();
  const { m, t } = useI18n();
  const [email, setEmail] = useState(user.email);
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [needCode, setNeedCode] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const passwordRef = useRef<HTMLInputElement>(null);

  if (!lock) return null;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await unlock({ email, password, totp_code: needCode ? code : undefined });
      setPassword("");
      setCode("");
      setNeedCode(false);
    } catch (err) {
      if (err instanceof ApiError && err.code === "mfa_required") setNeedCode(true);
      else if (err instanceof ApiError && err.isNetwork) setError(m.auth.errorNetwork);
      else if (err instanceof ApiError && err.status === 429) setError(m.auth.errorLocked);
      else setError(needCode ? m.auth.errorMfa : m.auth.errorCredentials);
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <div aria-hidden className="fixed inset-0 z-40 bg-paper" />
      <Dialog
        open
        onOpenChange={() => {}}
        dismissible={false}
        size="sm"
        initialFocus={passwordRef}
        title={
          <span className="flex items-center gap-2">
            <Lock aria-hidden className="size-5 text-ink-2" />
            {lock === "idle" ? m.auth.lockIdleTitle : m.auth.lockExpiredTitle}
          </span>
        }
        description={m.auth.lockBody}
      >
        <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
          <p className="text-dense text-ink-2">{t(m.auth.lockSignInAs, { name: user.full_name ?? user.email })}</p>
          <Field label={m.auth.email}>
            <Input value={email} onChange={(e) => setEmail(e.target.value)} autoComplete="username" lang="en" />
          </Field>
          <Field label={m.auth.password} error={error && !needCode ? error : undefined}>
            <Input
              ref={passwordRef}
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              autoComplete="current-password"
            />
          </Field>
          {needCode ? (
            <Field label={m.auth.mfaCode} error={error && needCode ? error : undefined}>
              <Input
                value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
                inputMode="numeric"
                autoComplete="one-time-code"
                className="tabular font-mono tracking-[0.3em]"
              />
            </Field>
          ) : null}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <Button variant="quiet" onClick={() => void signOut()}>
              {m.auth.lockSwitchUser}
            </Button>
            <Button type="submit" variant="primary" busy={busy}>
              {busy ? m.auth.submitting : m.auth.submit}
            </Button>
          </div>
        </form>
      </Dialog>
    </>
  );
}

export function IdleWarning() {
  const { idleCountdown, stayActive, lock } = useSession();
  const { m, t } = useI18n();
  if (idleCountdown === null || lock) return null;
  return (
    <Dialog
      open
      onOpenChange={(o) => !o && stayActive()}
      size="sm"
      title={m.auth.idleWarningTitle}
      footer={
        <Button variant="primary" onClick={stayActive}>
          {m.auth.stayActive}
        </Button>
      }
    >
      <p className="text-body text-ink-2">
        {t(m.auth.idleWarningBody, { seconds: idleCountdown })}
      </p>
    </Dialog>
  );
}
