/**
 * The web app's Content-Security-Policy, set per request by proxy.ts.
 *
 * Next.js (16.x, app/guides/content-security-policy.md) reads the nonce out of
 * the request's Content-Security-Policy header while it renders and puts it on
 * its own bootstrap and chunk scripts. Every route is dynamically rendered
 * (the root layout reads cookies), so every HTML response gets a fresh nonce.
 *
 * - script-src: the nonce plus 'strict-dynamic', no 'unsafe-inline'. Scripts
 *   that a nonced script loads (route chunks) inherit trust. 'self' is only
 *   a fallback for browsers without CSP3; CSP3 browsers ignore it under
 *   'strict-dynamic', so a same-origin file (an uploaded document) can never
 *   be loaded as a script.
 * - style-src keeps 'unsafe-inline': React `style={...}` attributes cannot
 *   carry a nonce, and a nonce in style-src would make browsers ignore
 *   'unsafe-inline'. Styles cannot run script.
 * - object-src blob: lets the source viewer show a fetched PDF in <object>
 *   (components/clinical/DocumentFile); only same-origin script can mint a
 *   blob: URL.
 * - worker-src 'self' allows /sw.js.
 * - No upgrade-insecure-requests: every subresource is same-origin and the
 *   edge sends HSTS, and the directive would break the plain-HTTP local and
 *   CI runs of the production build.
 * - 'unsafe-eval' only in `next dev` (React's dev tooling uses eval).
 */
export function buildCsp(nonce: string, { dev = false }: { dev?: boolean } = {}): string {
  return [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}' 'strict-dynamic'${dev ? " 'unsafe-eval'" : ""}`,
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    "connect-src 'self'",
    "media-src 'self' blob:",
    "worker-src 'self'",
    "manifest-src 'self'",
    "object-src blob:",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
  ].join("; ");
}

/** 128 random bits, base64. A fresh one per request. */
export function newNonce(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin);
}
