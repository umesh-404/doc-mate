"use client";

import { Checkbox } from "@/components/ui/Checkbox";
import { Dialog } from "@/components/ui/Dialog";
import { Kbd } from "@/components/ui/Kbd";
import { useI18n } from "@/lib/i18n/client";
import { setShortcutsDisabled, useShortcutsDisabled } from "@/lib/shortcuts";

export function ShortcutsDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (o: boolean) => void }) {
  const { m } = useI18n();
  const off = useShortcutsDisabled();
  const rows: [string, string][] = [
    ["j", m.shortcuts.next],
    ["k", m.shortcuts.prev],
    ["/", m.shortcuts.search],
    ["n", m.shortcuts.newPatient],
    ["?", m.shortcuts.help],
  ];
  return (
    <Dialog open={open} onOpenChange={onOpenChange} title={m.shortcuts.title} description={m.shortcuts.intro} size="sm">
      <dl className="divide-y divide-line">
        {rows.map(([k, label]) => (
          <div key={k} className="flex items-center justify-between py-2 text-dense">
            <dt className="text-ink">{label}</dt>
            <dd>
              <Kbd>{k}</Kbd>
            </dd>
          </div>
        ))}
      </dl>
      <Checkbox className="mt-4" checked={off} onCheckedChange={setShortcutsDisabled}>
        {m.shortcuts.disable}
      </Checkbox>
    </Dialog>
  );
}
