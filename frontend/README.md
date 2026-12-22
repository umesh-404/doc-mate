# Doc-mate frontend

Next.js 16 (App Router, React 19), TypeScript 5.9, Tailwind CSS 4, Base UI and
React Aria components, TanStack Query. Installable PWA. UI in English, Hindi,
Tamil and Telugu.

## Run

```bash
cd frontend
cp .env.example .env.local
npm install
npm run dev            # http://localhost:3000, /api proxied to API_PROXY_TARGET
```

| Command              | Purpose                                                  |
| -------------------- | -------------------------------------------------------- |
| `npm run build`      | Production build (`output: "standalone"`)                |
| `npm run typecheck`  | `tsc --noEmit`                                           |
| `npm run lint`       | ESLint 9 flat config                                     |
| `npm test`           | Vitest unit and component tests                          |
| `npm run test:e2e`   | Playwright smoke and accessibility tests (API mocked)    |

Screenshots for visual review: `SHOTS_DIR=/some/dir npx playwright test screenshots`.

## Environment

| Variable           | Where   | Purpose                                                                 |
| ------------------ | ------- | ----------------------------------------------------------------------- |
| `API_PROXY_TARGET` | dev     | Next rewrites `/api/*` here. In production Caddy routes `/api` instead. |
| `API_INTERNAL_URL` | server  | Session check for protected pages (`GET /auth/me` with the user's cookies). |
| `HOSPITAL_NAME`    | server  | Shown in the header and on the sign-in page.                            |

No API URL is compiled into the browser bundle: the browser always calls
same-origin `/api/*`.

## Production

`npm run build`, then run `.next/standalone/server.js` with `.next/static` and
`public/` copied next to it. HSTS and the other edge headers are set by Caddy.
The Content-Security-Policy of every page is set here, by `proxy.ts`, with a
fresh script nonce per request (`lib/csp.ts`; no `'unsafe-inline'` script).
Caddy adds a stricter default only to responses that have no CSP (static
files). Every route is dynamically rendered already (the root layout reads
cookies), so the nonce costs no static optimisation. `tests/e2e/csp.spec.ts`
checks the policy in Chromium.

## Structure

- `app/` routes: `/login`, `(app)/account/{password,mfa}`, `(app)/reception/*`,
  `(app)/doctor/*`, `(app)/admin/*`, public `/display/[token]` (waiting-room
  TV); `/design-system` in development only.
- `proxy.ts` coarse route protection on session cookies and the per-request
  CSP nonce; `(app)/layout.tsx`
  verifies the session with the API.
- `lib/api/*` typed client, one module per API area. If the API is older
  than the frontend (a route answers 404 `not_found_route`), the screen says
  so instead of failing; `TODO(contract)` marks shapes still to be confirmed.
- `lib/labs/parse.ts` structured lab observations to trend series.
- `lib/offline/*` AES-GCM encrypted cache and outbox, wiped on sign-out.
- `components/ui` design system, `components/clinical` snapshot, labs, sources.

## Auth

Cookie session set by the API (`dm_access`, `dm_refresh` httpOnly; `dm_csrf`
readable). Every write sends `X-CSRF-Token`. A 401 triggers one refresh; if it
fails the screen locks in place for re-authentication. 15 minutes without
activity locks the screen.
