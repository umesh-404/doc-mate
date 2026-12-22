# syntax=docker/dockerfile:1
# =============================================================================
# Doc-mate frontend image (Next.js standalone server)
# =============================================================================
# Requires `output: 'standalone'` in next.config. The runtime stage contains
# only the traced server bundle, static assets and public/, runs as the
# unprivileged `node` user, and works with a read-only root filesystem
# (compose mounts tmpfs at /tmp and /app/.next/cache).
#
# The browser talks to the API through the same origin: Caddy routes /api/* to
# the backend, so NEXT_PUBLIC_API_URL defaults to the relative path "/api".
# Security headers (CSP, HSTS, ...) are set by Caddy, not by Next.
# -----------------------------------------------------------------------------

# node:24.24.0-trixie-slim (Node 24 LTS). Bump tag and digest together.
ARG NODE_IMAGE=node:24.24.0-trixie-slim@sha256:fc3d17e5f2086c620cceb5410af6a7b1e44e6e3079865fbd991101784c896fe6
# The runtime is plain debian:trixie-slim, the same base layer the node image
# is built on, plus the node binary only: npm, corepack, yarn and the C
# headers (about 30 MB) are build tools the server never runs. Bump together
# with NODE_IMAGE so both stay on the same Debian release.
ARG RUNTIME_IMAGE=debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979

# ----------------------------- deps ------------------------------------------
FROM ${NODE_IMAGE} AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN --mount=type=cache,target=/root/.npm \
    npm ci --no-audit --no-fund

# ----------------------------- builder ---------------------------------------
FROM ${NODE_IMAGE} AS builder
WORKDIR /app
ARG NEXT_PUBLIC_API_URL=/api
ENV NEXT_PUBLIC_API_URL=${NEXT_PUBLIC_API_URL} \
    NEXT_TELEMETRY_DISABLED=1 \
    NODE_ENV=production
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build \
    && test -f .next/standalone/server.js

# ----------------------------- runtime ---------------------------------------
FROM ${NODE_IMAGE} AS node

FROM ${RUNTIME_IMAGE} AS runtime
# node needs only glibc, libstdc++ and libgcc_s, all in debian:trixie-slim.
COPY --from=node /usr/local/bin/node /usr/local/bin/node
# Same unprivileged user as the official node image (uid/gid 1000).
RUN groupadd --gid 1000 node \
    && useradd --uid 1000 --gid node --no-create-home --shell /usr/sbin/nologin node \
    && node --version
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0

COPY --from=builder --chown=root:root /app/public ./public
COPY --from=builder --chown=root:root /app/.next/standalone ./
COPY --from=builder --chown=root:root /app/.next/static ./.next/static
# The incremental cache directory must be writable by the server; in
# production it is a tmpfs mount, this directory is only the mount point.
RUN mkdir -p .next/cache && chown 1000:1000 .next/cache

# The `node` user created above (uid 1000, as in the official image).
USER 1000:1000
EXPOSE 3000

# Serves a static file, so it checks the server without touching auth or the
# API. Fails while a drain marker exists (zero-downtime rollout).
HEALTHCHECK --interval=10s --timeout=4s --start-period=20s --retries=3 \
    CMD ["node", "-e", "require('fs').existsSync('/tmp/drain')&&process.exit(1);fetch('http://127.0.0.1:3000/manifest.webmanifest').then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"]

CMD ["node", "server.js"]
