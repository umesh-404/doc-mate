/** Replace `{name}` placeholders. Messages stay plain strings so the active
 *  locale's dictionary can be passed from server to client as props. */
export function interpolate(
  template: string,
  values: Record<string, string | number> = {},
): string {
  return template.replace(/\{(\w+)\}/g, (match, key: string) =>
    key in values ? String(values[key]) : match,
  );
}

/** Pick a plural form with Intl.PluralRules. `forms` is "one|other". */
export function plural(
  locale: string,
  count: number,
  forms: string,
  values: Record<string, string | number> = {},
): string {
  const [one, other] = forms.split("|");
  const rule = new Intl.PluralRules(locale).select(count);
  const chosen = rule === "one" ? one : (other ?? one);
  return interpolate(chosen ?? "", { count, ...values });
}
