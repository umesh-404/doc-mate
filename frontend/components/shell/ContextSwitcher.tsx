"use client";

import { Menu } from "@base-ui/react/menu";
import { Building2, Check, ChevronDown } from "lucide-react";
import { useI18n } from "@/lib/i18n/client";
import { useWorkContext } from "@/lib/work-context";
import { cn } from "@/lib/utils";

const itemCls =
  "flex min-h-target cursor-default items-center gap-2.5 px-3 py-2 text-dense text-ink outline-none data-highlighted:bg-primary-wash";

/**
 * Where this member of staff is working: facility and department. Always
 * visible in the header so a token is never issued in the wrong OPD. With a
 * single assignment it is plain text; with several it opens a menu grouped by
 * facility. An unchosen context is shown as a prompt, never guessed.
 */
export function ContextSwitcher() {
  const { m } = useI18n();
  const { options, current, needsChoice, choose, loading } = useWorkContext();
  if (loading && !current) return <span aria-hidden className="h-4 w-40 animate-pulse rounded bg-sunken max-sm:hidden" />;
  if (options.length === 0) {
    return <span className="truncate text-label text-ink-3 max-sm:hidden">{m.context.none}</span>;
  }
  const label = current ? `${current.facility.name} · ${current.department.name}` : m.context.choose;
  if (options.length === 1) {
    return (
      <span className="flex min-w-0 items-center gap-1.5 text-label text-ink-2" data-testid="work-context">
        <Building2 aria-hidden className="size-3.5 shrink-0 text-ink-3" />
        <span className="truncate">{label}</span>
      </span>
    );
  }
  const byFacility = new Map<string, typeof options>();
  for (const o of options) byFacility.set(o.facility.id, [...(byFacility.get(o.facility.id) ?? []), o]);
  return (
    <Menu.Root>
      <Menu.Trigger
        data-testid="work-context"
        aria-label={`${m.context.label}: ${label}`}
        className={cn(
          "inline-flex h-8 min-w-0 max-w-[22rem] items-center gap-1.5 rounded-control px-2 text-label hover:bg-sunken data-popup-open:bg-sunken pointer-coarse:h-10",
          needsChoice ? "border border-dashed border-warning text-warning" : "text-ink-2",
        )}
      >
        <Building2 aria-hidden className="size-3.5 shrink-0" />
        <span className="truncate">{label}</span>
        <ChevronDown aria-hidden className="size-3.5 shrink-0" />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner sideOffset={4} align="start" className="z-50">
          <Menu.Popup className="max-h-[70vh] min-w-64 overflow-y-auto rounded-control border border-line bg-surface py-1 shadow-overlay outline-none">
            <Menu.RadioGroup value={current?.key ?? ""} onValueChange={(v) => choose(String(v))}>
              {Array.from(byFacility.values()).map((group) => (
                <Menu.Group key={group[0]!.facility.id} className="border-b border-line py-1 last:border-b-0">
                  <Menu.GroupLabel className="px-3 pt-1 pb-0.5 text-micro text-ink-3">{group[0]!.facility.name}</Menu.GroupLabel>
                  {group.map((o) => (
                    <Menu.RadioItem key={o.key} value={o.key} className={itemCls}>
                      <span className="flex w-4 justify-center">
                        <Menu.RadioItemIndicator>
                          <Check aria-hidden className="size-4 text-primary" />
                        </Menu.RadioItemIndicator>
                      </span>
                      <span className="flex-1">{o.department.name}</span>
                      {o.department.token_prefix ? (
                        <span className="font-mono text-micro text-ink-3">{o.department.token_prefix}</span>
                      ) : null}
                    </Menu.RadioItem>
                  ))}
                </Menu.Group>
              ))}
            </Menu.RadioGroup>
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  );
}

/** Shown in place of a department-scoped screen until a context is chosen. */
export function ChooseContextPrompt() {
  const { m } = useI18n();
  const { options, choose, error } = useWorkContext();
  if (error) return null;
  if (options.length === 0) {
    return (
      <div className="flex flex-col gap-1 border-l-2 border-line py-2 pl-4">
        <p className="text-h3">{m.context.noneTitle}</p>
        <p className="max-w-prose text-dense text-ink-2">{m.context.noneBody}</p>
      </div>
    );
  }
  return (
    <section aria-labelledby="ctx-h" className="flex max-w-xl flex-col gap-3">
      <h2 id="ctx-h" className="text-h2">
        {m.context.chooseTitle}
      </h2>
      <p className="text-dense text-ink-2">{m.context.chooseBody}</p>
      <ul className="divide-y divide-line rounded-card border border-line bg-surface">
        {options.map((o) => (
          <li key={o.key}>
            <button
              type="button"
              onClick={() => choose(o.key)}
              className="flex min-h-12 w-full items-center gap-3 px-4 py-2 text-left hover:bg-sunken"
            >
              <span className="flex-1">
                <span className="block text-body font-medium">{o.department.name}</span>
                <span className="block text-micro text-ink-3">{o.facility.name}</span>
              </span>
              {o.department.token_prefix ? <span className="font-mono text-label text-ink-2">{o.department.token_prefix}</span> : null}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
