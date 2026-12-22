import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";

export const STATE_FILE = resolve(__dirname, "../../test-results/real-state.json");

/**
 * Creates a fresh administrator through the backend CLI (the documented
 * bootstrap path). The CLI generates a one-time password and the account
 * must change it and enrol MFA at first sign-in, which the admin test
 * walks through.
 */
export default function globalSetup() {
  const backend = resolve(__dirname, "../../../backend");
  const python = process.env.REAL_BACKEND_PYTHON ?? join(backend, ".venv/bin/python");
  const email = `e2e-admin-${Date.now()}@demo.test`;
  const out = execFileSync(python, ["-m", "app.cli", "create-admin", "--email", email, "--name", "Records Officer"], {
    cwd: backend,
    input: "\n", // empty line: let the CLI generate the one-time password
    env: process.env,
    encoding: "utf8",
  });
  const lines = out.trim().split("\n");
  const marker = lines.findIndex((l) => l.startsWith("One-time password"));
  const password = marker >= 0 ? lines[marker + 1]?.trim() : undefined;
  if (!password) throw new Error(`create-admin did not print a one-time password:\n${out}`);
  mkdirSync(resolve(STATE_FILE, ".."), { recursive: true });
  writeFileSync(STATE_FILE, JSON.stringify({ admin: { email, password } }));
}
