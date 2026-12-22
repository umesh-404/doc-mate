"use client";

import { useEffect, useRef, useSyncExternalStore } from "react";

/**
 * Single-key shortcuts (j/k, /, ?, n). Ignored while typing in a field and
 * while a modal is open. WCAG 2.1.4: users can turn them off; the choice is
 * remembered on this device.
 */

const DISABLED_KEY = "dm_shortcuts_off";
const listeners = new Set<() => void>();

function readDisabled(): boolean {
  try {
    return window.localStorage.getItem(DISABLED_KEY) === "1";
  } catch {
    return false;
  }
}

export function setShortcutsDisabled(off: boolean): void {
  try {
    if (off) window.localStorage.setItem(DISABLED_KEY, "1");
    else window.localStorage.removeItem(DISABLED_KEY);
  } catch {
    /* storage blocked */
  }
  for (const fn of listeners) fn();
}

export function useShortcutsDisabled(): boolean {
  return useSyncExternalStore(
    (fn) => {
      listeners.add(fn);
      return () => {
        listeners.delete(fn);
      };
    },
    readDisabled,
    () => false,
  );
}

function isTyping(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  const tag = target.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return true;
  return Boolean(target.closest("[role=combobox],[role=spinbutton],[role=textbox]"));
}

export type ShortcutMap = Partial<Record<string, (e: KeyboardEvent) => void>>;

export function useShortcuts(map: ShortcutMap, enabled = true): void {
  const disabled = useShortcutsDisabled();
  const ref = useRef(map);
  useEffect(() => {
    ref.current = map;
  });
  useEffect(() => {
    if (!enabled || disabled) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey) return;
      if (isTyping(e.target)) return;
      if (document.querySelector("[role=dialog][aria-modal=true]")) return;
      const fn = ref.current[e.key];
      if (fn) {
        e.preventDefault();
        fn(e);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [enabled, disabled]);
}

/** Move focus between elements marked data-nav-item inside a container. */
export function moveFocus(container: HTMLElement | null, delta: 1 | -1): void {
  if (!container) return;
  const items = Array.from(container.querySelectorAll<HTMLElement>("[data-nav-item]"));
  if (items.length === 0) return;
  const current = items.findIndex((el) => el === document.activeElement || el.contains(document.activeElement));
  const next = items[Math.max(0, Math.min(items.length - 1, current === -1 ? 0 : current + delta))];
  next?.focus();
  next?.scrollIntoView({ block: "nearest" });
}
