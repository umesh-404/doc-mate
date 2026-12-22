import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests against a REAL API (no network mocks).
 *
 * Prerequisites (see tests/real/global-setup.ts):
 *  - the FastAPI app running at REAL_API_URL (default http://127.0.0.1:8419)
 *    with JOB_QUEUE_MODE=eager, migrated and seeded with
 *    `python -m scripts.seed_demo` and `python -m scripts.seed_facility`;
 *  - the same environment (DATABASE_URL and friends) in this shell, so the
 *    setup can create a fresh admin with `python -m app.cli create-admin`.
 *
 * The web server is a production build with the `/api` rewrite baked in
 * (rewrites are resolved at build time), kept in `.next-real` so it does not
 * replace the default build used by the mocked suite.
 */
const PORT = Number(process.env.REAL_WEB_PORT ?? 3200);
const API = (process.env.REAL_API_URL ?? "http://127.0.0.1:8419").replace(/\/$/, "");

export default defineConfig({
  testDir: "tests/real",
  globalSetup: "./tests/real/global-setup.ts",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 90_000,
  expect: { timeout: 15_000 },
  reporter: [["list"]],
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    trace: "retain-on-failure",
    ...devices["Desktop Chrome"],
    viewport: { width: 1440, height: 900 },
  },
  webServer: {
    command: [
      `NEXT_DIST_DIR=.next-real API_PROXY_TARGET=${API} npx next build`,
      "cp -r .next-real/static .next-real/standalone/.next-real/",
      "cp -r public .next-real/standalone/",
      `cd .next-real/standalone && PORT=${PORT} HOSTNAME=127.0.0.1 API_INTERNAL_URL=${API} node server.js`,
    ].join(" && "),
    url: `http://127.0.0.1:${PORT}/login`,
    reuseExistingServer: true,
    timeout: 300_000,
  },
});
