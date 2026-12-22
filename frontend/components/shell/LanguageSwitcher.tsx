"use client";

import { Menu } from "@base-ui/react/menu";
import { Check, ChevronDown, Languages } from "lucide-react";
import { locales, nativeLabels, shortLabels } from "@/lib/i18n/config";
import { useI18n } from "@/lib/i18n/client";
import { cn } from "@/lib/utils";

/** Native-script labels; each item carries its own lang for screen readers. */
export function LanguageSwitcher({ compact = false }: { compact?: boolean }) {
  const { locale, setLocale, m, switching } = useI18n();
  return (
    <Menu.Root>
      <Menu.Trigger
        aria-label={`${m.header.language}: ${nativeLabels[locale]}`}
        aria-busy={switching || undefined}
        className="inline-flex h-8 items-center gap-1.5 rounded-control px-2 text-label text-ink-2 hover:bg-sunken hover:text-ink data-popup-open:bg-sunken pointer-coarse:h-10"
      >
        <Languages aria-hidden className="size-4" />
        <span lang={locale} className={cn(!compact && "max-sm:hidden")}>
          {compact ? shortLabels[locale] : nativeLabels[locale]}
        </span>
        <span lang={locale} className={cn("sm:hidden", compact && "hidden")}>
          {shortLabels[locale]}
        </span>
        <ChevronDown aria-hidden className="size-3.5" />
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner sideOffset={4} align="end" className="z-50">
          <Menu.Popup className="min-w-44 rounded-control border border-line bg-surface py-1 shadow-overlay outline-none">
            <Menu.RadioGroup value={locale} onValueChange={(v) => setLocale(v as typeof locale)}>
              {locales.map((l) => (
                <Menu.RadioItem
                  key={l}
                  value={l}
                  lang={l}
                  className="grid min-h-target cursor-default grid-cols-[1rem_1fr] items-center gap-2 px-3 py-2 text-dense text-ink outline-none data-highlighted:bg-primary-wash"
                >
                  <Menu.RadioItemIndicator className="text-primary">
                    <Check aria-hidden className="size-4" />
                  </Menu.RadioItemIndicator>
                  <span className="col-start-2">{nativeLabels[l]}</span>
                </Menu.RadioItem>
              ))}
            </Menu.RadioGroup>
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  );
}
