"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { DateField, NumberField } from "@/components/ui/AriaFields";
import { Button } from "@/components/ui/Button";
import { Field, Input } from "@/components/ui/Field";
import { Segmented } from "@/components/ui/Segmented";
import { Select } from "@/components/ui/Select";
import type { NewPatient, Sex } from "@/lib/api/types";
import { locales, nativeLabels, type Locale } from "@/lib/i18n/config";
import { useI18n } from "@/lib/i18n/client";
import { useCreatePatient } from "@/lib/queries";
import { useToast } from "@/components/ui/Toast";
import { useWorkContext } from "@/lib/work-context";
import { DuplicatePanel, useDuplicateCheck } from "./DuplicateCheck";
import { Page, PageHeader } from "./PageHeader";

type FieldKey = "name" | "sex" | "age" | "phone" | "abha";

export interface RegisterValues {
  name: string;
  sex: Sex | null;
  ageMode: "age" | "dob";
  age: number | null;
  dob: string | null;
  phone: string;
  abha: string;
  language: Locale;
}

export function validateRegister(v: RegisterValues): Partial<Record<FieldKey, true>> {
  const e: Partial<Record<FieldKey, true>> = {};
  if (!v.name.trim()) e.name = true;
  if (!v.sex) e.sex = true;
  if (v.ageMode === "age" ? v.age === null || v.age < 0 || v.age > 120 : !v.dob) e.age = true;
  const phone = v.phone.replace(/\D/g, "");
  if (phone && !/^[6-9]\d{9}$/.test(phone.replace(/^91(?=\d{10}$)/, ""))) e.phone = true;
  const abha = v.abha.replace(/\D/g, "");
  if (abha && abha.length !== 14) e.abha = true;
  return e;
}

function todayIso(): string {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

/**
 * Patient registration. Sex has no default. Errors appear after a field is
 * left or on submit, with a summary that links to each field. Offline, the
 * record is saved on the device and labelled as not yet on the server.
 */
export function RegisterForm() {
  const { m, p, t, locale } = useI18n();
  const router = useRouter();
  const params = useSearchParams();
  const { notify } = useToast();
  const create = useCreatePatient();
  const { current } = useWorkContext();
  const [v, setV] = useState<RegisterValues>({
    name: params.get("name") ?? "",
    sex: null,
    ageMode: "age",
    age: null,
    dob: null,
    phone: "",
    abha: "",
    language: locale,
  });
  const [touched, setTouched] = useState<Partial<Record<FieldKey, boolean>>>({});
  const [submitted, setSubmitted] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const [serverError, setServerError] = useState<string | null>(null);
  const summaryRef = useRef<HTMLDivElement>(null);
  const errors = validateRegister(v);
  const show = (k: FieldKey) => (submitted || touched[k]) && errors[k];
  const touch = (k: FieldKey) => () => setTouched((s) => ({ ...s, [k]: true }));
  const set = <K extends keyof RegisterValues>(k: K, val: RegisterValues[K]) => setV((s) => ({ ...s, [k]: val }));

  const messages: Record<FieldKey, string> = {
    name: m.register.nameError,
    sex: m.register.sexError,
    age: m.register.ageError,
    phone: m.register.phoneError,
    abha: m.register.abhaError,
  };
  const ids: Record<FieldKey, string> = { name: "reg-name", sex: "reg-sex", age: "reg-age", phone: "reg-phone", abha: "reg-abha" };
  const errorKeys = (Object.keys(errors) as FieldKey[]).filter((k) => errors[k]);
  const dup = useDuplicateCheck(v, current?.facility.id);
  const [differentPerson, setDifferentPerson] = useState(false);
  const blocking = (dup.data?.candidates ?? []).some((c) => c.match !== "possible");
  const dupUnresolved = blocking && !differentPerson;

  useEffect(() => {
    if (attempt > 0) summaryRef.current?.focus();
  }, [attempt]);

  const save = async (andUpload: boolean) => {
    setSubmitted(true);
    setServerError(null);
    if (errorKeys.length > 0) {
      setAttempt((a) => a + 1);
      return;
    }
    if (dupUnresolved) {
      document.getElementById("dup-panel")?.focus();
      return;
    }
    const body: NewPatient = {
      full_name: v.name.trim(),
      sex: v.sex ?? undefined,
      preferred_language: v.language,
      phone: v.phone.replace(/\D/g, "") || undefined,
      abha_id: v.abha.replace(/\D/g, "") || undefined,
      ...(v.ageMode === "age" ? { age: v.age ?? undefined } : { date_of_birth: v.dob ?? undefined }),
      ...(current ? { facility_id: current.facility.id } : {}),
    };
    try {
      const res = await create.mutateAsync(body);
      if (res.queued) {
        notify(m.register.savedOffline);
        router.push("/reception/patients");
        return;
      }
      router.push(`/reception/patients/${res.data.id}${andUpload ? "#upload" : ""}`);
    } catch (err) {
      setServerError(t(m.register.serverError, { message: err instanceof Error ? err.message : "?" }));
    }
  };

  return (
    <Page>
      <PageHeader title={m.register.title} description={m.register.intro} />
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void save(true);
        }}
        noValidate className="flex max-w-2xl flex-col gap-8">
        {submitted && errorKeys.length > 0 ? (
          <div
            ref={summaryRef}
            tabIndex={-1}
            role="alert"
            className="rounded-card border-2 border-critical bg-critical-surface px-4 py-3 outline-none focus:outline-2 focus:outline-focus"
          >
            <p className="font-semibold text-ink">{p(errorKeys.length, m.register.errorSummary)}</p>
            <ul className="mt-1 list-disc pl-5 text-dense">
              {errorKeys.map((k) => (
                <li key={k}>
                  <a href={`#${ids[k]}`} className="inline-block min-h-6 py-0.5 text-critical underline underline-offset-2">
                    {messages[k]}
                  </a>
                </li>
              ))}
            </ul>
          </div>
        ) : null}
        {serverError ? (
          <p role="alert" className="rounded-card border border-warning/40 bg-warning-surface px-4 py-3 text-dense">
            {serverError}
          </p>
        ) : null}

        <fieldset className="flex flex-col gap-5">
          <legend className="mb-3 text-h3">{m.register.identity}</legend>
          <Field id={ids.name} label={m.register.fullName} hint={m.register.fullNameHint} error={show("name") ? messages.name : null} required>
            <Input
              value={v.name}
              onChange={(e) => set("name", e.target.value)}
              onBlur={touch("name")}
              autoComplete="off"
              spellCheck={false}
              className="max-w-md"
            />
          </Field>
          <Field id={ids.sex} label={m.register.sex} error={show("sex") ? messages.sex : null} required>
            <Segmented<Sex>
              value={v.sex}
              onValueChange={(s) => {
                set("sex", s);
                touch("sex")();
              }}
              options={[
                { value: "F", label: m.sex.F },
                { value: "M", label: m.sex.M },
                { value: "O", label: m.sex.O },
              ]}
            />
          </Field>
          <div className="flex flex-col gap-2">
            {v.ageMode === "age" ? (
              <Field id={ids.age} label={m.register.age} error={show("age") ? messages.age : null} required>
                <NumberField value={v.age} onChange={(n) => set("age", n)} minValue={0} maxValue={120} onBlur={touch("age")} />
              </Field>
            ) : (
              <Field id={ids.age} label={m.register.dob} error={show("age") ? messages.age : null} required>
                <DateField value={v.dob} onChange={(d) => set("dob", d)} maxValue={todayIso()} onBlur={touch("age")} />
              </Field>
            )}
            <button
              type="button"
              className="self-start text-label text-primary underline underline-offset-2"
              onClick={() => set("ageMode", v.ageMode === "age" ? "dob" : "age")}
            >
              {v.ageMode === "age" ? m.register.useDob : m.register.useAge}
            </button>
          </div>
        </fieldset>

        <fieldset className="flex flex-col gap-5">
          <legend className="mb-3 text-h3">{m.register.contact}</legend>
          <Field id={ids.phone} label={m.register.phone} hint={m.register.phoneHint} error={show("phone") ? messages.phone : null}>
            <Input
              type="tel"
              inputMode="numeric"
              autoComplete="off"
              value={v.phone}
              onChange={(e) => set("phone", e.target.value)}
              onBlur={touch("phone")}
              className="max-w-xs font-mono tabular"
            />
          </Field>
          <Field id={ids.abha} label={m.register.abha} hint={m.register.abhaHint} error={show("abha") ? messages.abha : null}>
            <Input
              inputMode="numeric"
              autoComplete="off"
              value={v.abha}
              onChange={(e) => set("abha", e.target.value)}
              onBlur={touch("abha")}
              className="max-w-xs font-mono tabular"
            />
          </Field>
          <Field label={m.register.language}>
            <Select<Locale>
              value={v.language}
              onValueChange={(l) => set("language", l)}
              options={locales.map((l) => ({ value: l, label: nativeLabels[l], lang: l }))}
              className="max-w-xs"
            />
          </Field>
        </fieldset>

        {dup.data && (dup.data.candidates.length > 0 || dup.data.abha_registered_elsewhere) ? (
          <DuplicatePanel
            result={dup.data}
            differentPerson={differentPerson}
            onDifferentPerson={setDifferentPerson}
            showRequired={submitted && dupUnresolved}
          />
        ) : null}

        <div className="flex flex-wrap gap-3 border-t border-line pt-5">
          <Button type="submit" variant="primary" busy={create.isPending}>
            {create.isPending ? m.register.saving : m.register.submitAndUpload}
          </Button>
          <Button onClick={() => void save(false)} disabled={create.isPending}>
            {m.register.submit}
          </Button>
        </div>
      </form>
    </Page>
  );
}
