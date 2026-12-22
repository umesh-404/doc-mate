"use client";

import { Eye, EyeOff } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { login, me } from "@/lib/api/auth";
import { ApiError, refreshSession } from "@/lib/api/client";
import type { SessionUser } from "@/lib/api/types";
import { useI18n } from "@/lib/i18n/client";
import { beginSession } from "@/lib/session";
import { homeFor } from "@/lib/session-home";

function safeNext(raw: string | null): string | null {
  if (!raw || !raw.startsWith("/") || raw.startsWith("//") || raw.startsWith("/login")) return null;
  return raw;
}

export function LoginForm() {
  const { m, t } = useI18n();
  const router = useRouter();
  const params = useSearchParams();
  const next = safeNext(params.get("next"));
  const [step, setStep] = useState<"credentials" | "mfa">("credentials");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const [show, setShow] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [touched, setTouched] = useState({ email: false, password: false });
  const [busy, setBusy] = useState(false);
  const codeRef = useRef<HTMLInputElement>(null);

  const go = (user: SessionUser) => {
    if (user.must_change_password) router.replace("/account/password?forced=1");
    else router.replace(next ?? homeFor(user.role));
    router.refresh();
  };

  // An expired access cookie with a live refresh cookie: resume silently.
  useEffect(() => {
    if (!params.get("next") && !params.get("resume")) return;
    let active = true;
    void (async () => {
      const ok = await refreshSession();
      if (!ok || !active) return;
      try {
        const user = await me();
        if (!active) return;
        await beginSession(user, { resumed: true });
        go(user);
      } catch {
        /* stay on the form */
      }
    })();
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (step === "mfa") codeRef.current?.focus();
  }, [step]);

  const emailError = touched.email && !email.trim() ? m.common.required : null;
  const passwordError = touched.password && !password ? m.common.required : null;

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    setTouched({ email: true, password: true });
    if (!email.trim() || !password) return;
    if (step === "mfa" && code.length !== 6) {
      setError(m.auth.errorMfa);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const user = await login({
        email: email.trim(),
        password,
        totp_code: step === "mfa" ? code : undefined,
      });
      await beginSession(user);
      go(user);
    } catch (err) {
      setBusy(false);
      if (err instanceof ApiError) {
        if (err.code === "mfa_required") {
          if (step === "mfa") setError(m.auth.errorMfa);
          setStep("mfa");
          return;
        }
        if (err.isNetwork) return setError(m.auth.errorNetwork);
        if (err.status === 429) return setError(m.auth.errorLocked);
        if (err.status === 401 || err.status === 400 || err.status === 422) {
          return setError(step === "mfa" ? m.auth.errorMfa : m.auth.errorCredentials);
        }
        return setError(t(m.auth.errorGeneric, { code: err.status }));
      }
      setError(t(m.auth.errorGeneric, { code: "?" }));
    }
  };

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-5">
      {error ? (
        <p role="alert" className="rounded-control border border-critical/40 bg-critical-surface px-3 py-2 text-dense text-ink">
          {error}
        </p>
      ) : null}
      {step === "credentials" ? (
        <>
          <Field label={m.auth.email} error={emailError}>
            <Input
              name="username"
              autoComplete="username"
              autoCapitalize="none"
              spellCheck={false}
              lang="en"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              onBlur={() => setTouched((s) => ({ ...s, email: true }))}
              required
            />
          </Field>
          <Field label={m.auth.password} error={passwordError}>
            <div className="relative">
              <Input
                name="password"
                type={show ? "text" : "password"}
                autoComplete="current-password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                onBlur={() => setTouched((s) => ({ ...s, password: true }))}
                className="pr-12"
                required
              />
              <button
                type="button"
                onClick={() => setShow((s) => !s)}
                aria-pressed={show}
                aria-label={show ? m.auth.hidePassword : m.auth.showPassword}
                className="absolute inset-y-0 right-0 flex w-11 items-center justify-center text-ink-2 hover:text-ink"
              >
                {show ? <EyeOff aria-hidden className="size-4" /> : <Eye aria-hidden className="size-4" />}
              </button>
            </div>
          </Field>
          <p className="text-micro text-ink-3">{m.auth.sharedTerminalHint}</p>
        </>
      ) : (
        <>
          <div>
            <h2 className="text-h2">{m.auth.mfaTitle}</h2>
            <p className="mt-1 text-dense text-ink-2">{m.auth.mfaBody}</p>
          </div>
          <Field label={m.auth.mfaCode}>
            <Input
              ref={codeRef}
              name="totp"
              inputMode="numeric"
              autoComplete="one-time-code"
              pattern="\d{6}"
              maxLength={6}
              value={code}
              onChange={(e) => setCode(e.target.value.replace(/\D/g, "").slice(0, 6))}
              className="w-44 font-mono text-[1.25rem] tracking-[0.35em] tabular"
            />
          </Field>
        </>
      )}
      <div className="flex flex-wrap items-center gap-3">
        <Button type="submit" variant="primary" busy={busy} className="min-w-32">
          {busy ? m.auth.submitting : step === "mfa" ? m.auth.mfaSubmit : m.auth.submit}
        </Button>
        {step === "mfa" ? (
          <Button
            variant="quiet"
            onClick={() => {
              setStep("credentials");
              setCode("");
              setPassword("");
              setError(null);
            }}
          >
            {m.auth.mfaBack}
          </Button>
        ) : null}
      </div>
    </form>
  );
}
