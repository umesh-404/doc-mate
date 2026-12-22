"use client";

import { useMutation } from "@tanstack/react-query";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { QrCode } from "@/components/ui/QrCode";
import { useToast } from "@/components/ui/Toast";
import { mfaSetup, mfaVerify } from "@/lib/api/auth";
import { ApiError } from "@/lib/api/client";
import { useI18n } from "@/lib/i18n/client";
import { useSession } from "@/lib/session";
import { homeFor } from "@/lib/session-home";
import { Page, PageHeader } from "./PageHeader";

/** "JBSWY3DPEHPK3PXP" → "JBSW Y3DP EHPK 3PXP", for reading aloud or typing. */
export function groupSecret(secret: string): string {
  return secret.replace(/\s+/g, "").replace(/(.{4})(?=.)/g, "$1 ");
}

/**
 * Two-step verification enrolment. The password is asked for again first
 * (the API re-authenticates before it issues a secret), then the QR code is
 * shown (rendered here, never by a third party) or the key typed, and the
 * enrolment is confirmed with a 6-digit code.
 */
export function MfaSetup() {
  const { m } = useI18n();
  const { user, replaceUser } = useSession();
  const router = useRouter();
  const forced = useSearchParams().get("forced") === "1";
  const { notify } = useToast();
  const setup = useMutation({ mutationFn: mfaSetup });
  const [password, setPassword] = useState("");
  const [passwordTried, setPasswordTried] = useState(false);
  const [code, setCode] = useState("");
  const [tried, setTried] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (user.mfa_enabled) {
    return (
      <Page>
        <PageHeader title={m.mfa.title} description={m.mfa.alreadyOn} />
      </Page>
    );
  }

  const header = <PageHeader title={m.mfa.title} description={forced ? m.mfa.forced : m.mfa.intro} />;

  if (!setup.data) {
    const start = (e: React.FormEvent) => {
      e.preventDefault();
      setPasswordTried(true);
      if (!password) return;
      setup.mutate({ password }, { onSettled: () => setPassword("") });
    };
    const wrongPassword = setup.error instanceof ApiError && setup.error.code === "invalid_credentials";
    return (
      <Page>
        {header}
        <section aria-labelledby="mfa-reauth" className="flex max-w-md flex-col gap-3">
          <h2 id="mfa-reauth" className="text-h3">
            {m.mfa.reauthTitle}
          </h2>
          <p className="text-dense text-ink-2">{m.mfa.reauthHint}</p>
          <form noValidate onSubmit={start} className="flex flex-col gap-4">
            {setup.error ? (
              <p role="alert" className="rounded-control border border-critical/40 bg-critical-surface px-3 py-2 text-dense">
                {wrongPassword ? m.mfa.wrongPassword : m.mfa.setupFailed}
              </p>
            ) : null}
            <input type="text" name="username" autoComplete="username" value={user.email} readOnly hidden />
            <Field label={m.auth.currentPassword} error={passwordTried && !password && !setup.error ? m.common.required : null} required>
              <Input type="password" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
            </Field>
            <div>
              <Button type="submit" variant="primary" busy={setup.isPending}>
                {m.mfa.start}
              </Button>
            </div>
          </form>
        </section>
      </Page>
    );
  }
  const enrolment = setup.data;

  const valid = /^\d{6}$/.test(code);
  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setTried(true);
    setError(null);
    if (!valid) return;
    setBusy(true);
    try {
      const updated = await mfaVerify({ code });
      replaceUser(updated);
      notify(m.mfa.done);
      router.replace(homeFor(updated.role));
      router.refresh();
    } catch (err) {
      setBusy(false);
      setError(
        err instanceof ApiError && err.code === "mfa_invalid"
          ? m.mfa.wrongCode
          : err instanceof ApiError && err.code === "mfa_not_pending"
            ? m.mfa.expired
            : m.mfa.failed,
      );
    }
  };

  return (
    <Page>
      {header}
      <div className="grid max-w-3xl gap-8 md:grid-cols-[auto_minmax(0,1fr)]">
        <section aria-labelledby="mfa-scan" className="flex flex-col gap-3">
          <h2 id="mfa-scan" className="text-h3">
            {m.mfa.step1}
          </h2>
          <QrCode value={enrolment.otpauth_uri} label={m.mfa.qrLabel} size={208} />
          <p className="max-w-[16rem] text-micro text-ink-2">{m.mfa.scanHint}</p>
          <details className="text-dense">
            <summary className="cursor-pointer text-label text-ink-2">{m.mfa.cantScan}</summary>
            <p className="mt-2 text-micro text-ink-2">{m.mfa.typeKey}</p>
            <code className="mt-1 block font-mono text-data tracking-wide select-all" data-testid="mfa-secret" lang="en">
              {groupSecret(enrolment.secret)}
            </code>
          </details>
        </section>
        <section aria-labelledby="mfa-confirm" className="flex flex-col gap-3">
          <h2 id="mfa-confirm" className="text-h3">
            {m.mfa.step2}
          </h2>
          <form noValidate onSubmit={submit} className="flex max-w-xs flex-col gap-4">
            {error ? (
              <p role="alert" className="rounded-control border border-critical/40 bg-critical-surface px-3 py-2 text-dense">
                {error}
              </p>
            ) : null}
            <Field label={m.mfa.code} hint={m.mfa.codeHint} error={tried && !valid ? m.mfa.codeInvalid : null} required>
              <Input
                value={code}
                onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
                inputMode="numeric"
                autoComplete="one-time-code"
                className="font-mono tracking-[0.3em]"
                maxLength={6}
              />
            </Field>
            <div>
              <Button type="submit" variant="primary" busy={busy}>
                {m.mfa.confirm}
              </Button>
            </div>
          </form>
        </section>
      </div>
    </Page>
  );
}
