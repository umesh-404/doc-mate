"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { useToast } from "@/components/ui/Toast";
import { changePassword } from "@/lib/api/auth";
import { ApiError } from "@/lib/api/client";
import { useI18n } from "@/lib/i18n/client";
import { useSession } from "@/lib/session";
import { homeFor } from "@/lib/session-home";
import { Page, PageHeader } from "./PageHeader";

/** Mirrors the API default (PASSWORD_MIN_LENGTH = 15); the API stays the authority. */
export const MIN_PASSWORD = 15;

export function ChangePassword() {
  const { m } = useI18n();
  const { user, replaceUser } = useSession();
  const router = useRouter();
  const forced = useSearchParams().get("forced") === "1";
  const { notify } = useToast();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [repeat, setRepeat] = useState("");
  const [tried, setTried] = useState(false);
  const [touched, setTouched] = useState({ next: false, repeat: false });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const tooShort = next.length < MIN_PASSWORD;
  const mismatch = repeat !== next;
  const currentErr = tried && !current ? m.common.required : null;
  const nextErr = (tried || touched.next) && tooShort ? m.auth.passwordTooShort : null;
  const repeatErr = (tried || touched.repeat) && mismatch ? m.auth.passwordMismatch : null;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setTried(true);
    setError(null);
    if (!current || tooShort || mismatch) return;
    setBusy(true);
    try {
      const updated = await changePassword({ current_password: current, new_password: next });
      notify(m.auth.passwordChanged);
      replaceUser(updated);
      // Setup continues with MFA when the role requires it.
      router.replace(updated.mfa_required && !updated.mfa_enabled ? "/account/mfa?forced=1" : homeFor(user.role));
      router.refresh();
    } catch (err) {
      setBusy(false);
      if (err instanceof ApiError && (err.status === 400 || err.status === 401 || err.status === 403)) {
        setError(m.auth.passwordWrongCurrent);
      } else if (err instanceof ApiError && err.status === 422) {
        // The API's policy message ("Password must be at least 15
        // characters; is too common") is English and shown as-is.
        setError(err.message || m.auth.passwordTooShort);
      } else {
        setError(err instanceof Error ? err.message : m.states.loadErrorTitle);
      }
    }
  };

  return (
    <Page>
      <PageHeader title={m.auth.changePasswordTitle} description={forced ? m.auth.changePasswordForced : undefined} />
      <form onSubmit={submit} noValidate className="flex max-w-md flex-col gap-5">
        {error ? (
          <p role="alert" className="rounded-control border border-critical/40 bg-critical-surface px-3 py-2 text-dense">
            {error}
          </p>
        ) : null}
        <input type="text" name="username" autoComplete="username" value={user.email} readOnly hidden />
        <Field label={m.auth.currentPassword} error={currentErr} required>
          <Input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
        </Field>
        <Field label={m.auth.newPassword} hint={m.auth.passwordRules} error={nextErr} required>
          <Input
            type="password"
            autoComplete="new-password"
            value={next}
            onChange={(e) => setNext(e.target.value)}
            onBlur={() => setTouched((s) => ({ ...s, next: true }))}
            minLength={MIN_PASSWORD}
          />
        </Field>
        <Field label={m.auth.confirmPassword} error={repeatErr} required>
          <Input
            type="password"
            autoComplete="new-password"
            value={repeat}
            onChange={(e) => setRepeat(e.target.value)}
            onBlur={() => setTouched((s) => ({ ...s, repeat: true }))}
          />
        </Field>
        <div>
          <Button type="submit" variant="primary" busy={busy}>
            {m.common.save}
          </Button>
        </div>
      </form>
    </Page>
  );
}
