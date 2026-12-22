import type { NextConfig } from "next";

/**
 * Production target is a VPS behind Caddy.
 *
 * - `output: "standalone"` emits a self-contained server for a slim image.
 * - The browser always calls the API on the same origin under `/api/*`.
 *   In production Caddy routes `/api/*` to the FastAPI service (stripping the
 *   prefix), so one build serves every environment and auth cookies stay
 *   first-party. In local development, set `API_PROXY_TARGET` (for example
 *   http://localhost:8000) and Next rewrites `/api/*` to it instead.
 * - Security headers (CSP, HSTS, frame-ancestors) are set by Caddy, not here.
 */
const apiProxyTarget = process.env.API_PROXY_TARGET?.replace(/\/$/, "");

const nextConfig: NextConfig = {
  output: "standalone",
  // A second build (the real-backend e2e run) can live beside the default one.
  distDir: process.env.NEXT_DIST_DIR || ".next",
  reactStrictMode: true,
  poweredByHeader: false,
  async rewrites() {
    if (!apiProxyTarget) return [];
    return [{ source: "/api/:path*", destination: `${apiProxyTarget}/:path*` }];
  },
};

export default nextConfig;
