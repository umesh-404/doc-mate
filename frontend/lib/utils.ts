import { clsx, type ClassValue } from "clsx";
import { extendTailwindMerge } from "tailwind-merge";

/**
 * tailwind-merge must know the design system's custom theme names. Without
 * this, `text-dense` (a font size) is read as a text colour and silently
 * removes `text-on-primary`, which produced dark text on teal buttons.
 * Keep in sync with the @theme blocks in app/globals.css.
 */
const twMerge = extendTailwindMerge({
  extend: {
    theme: {
      text: ["display", "h1", "h2", "h3", "body", "dense", "label", "micro", "data", "hero"],
      radius: ["control", "card"],
      shadow: ["overlay"],
      spacing: ["control", "row", "target", "header"],
    },
  },
});

/** Merge Tailwind class names, resolving conflicts predictably. */
export function cn(...inputs: ClassValue[]): string {
  return twMerge(clsx(inputs));
}
