/** Theme preference: stored in a cookie so the server renders the right
 *  data-theme attribute and no inline script is needed (CSP-friendly). */
export const THEME_COOKIE = "dm_theme";
export type ThemePref = "light" | "dark" | "system";

export function isThemePref(v: unknown): v is ThemePref {
  return v === "light" || v === "dark" || v === "system";
}

export function applyTheme(pref: ThemePref): void {
  document.cookie = `${THEME_COOKIE}=${pref}; Path=/; Max-Age=31536000; SameSite=Lax`;
  const root = document.documentElement;
  if (pref === "system") delete root.dataset.theme;
  else root.dataset.theme = pref;
}

export function readThemePref(): ThemePref {
  if (typeof document === "undefined") return "system";
  const v = document.documentElement.dataset.theme;
  return v === "light" || v === "dark" ? v : "system";
}
