# syntax=docker/dockerfile:1
# Caddy 2.11.9 with the CrowdSec bouncer (+ AppSec WAF) and rate limiting.
#
#   github.com/hslatman/caddy-crowdsec-bouncer  v0.15.2  (http + appsec)
#   github.com/mholt/caddy-ratelimit             commit 5625512f24f6 (2026-06-12;
#                                                the only tag, v0.1.0, predates
#                                                metrics and subnet keys)
#
# Bump tags and digests together. Validate a new build with:
#   docker run --rm -v "$PWD/Caddyfile:/etc/caddy/Caddyfile:ro" \
#     -e DOMAIN=example.in -e ACME_EMAIL=ops@example.in -e CROWDSEC_BOUNCER_KEY=x \
#     <image> caddy validate --config /etc/caddy/Caddyfile

FROM caddy:2.11.9-builder-alpine@sha256:9b3b78b3c3217d80a9c3b1ed0bef225f88a08b13b6ab49d2acb9c25236ce2d8b AS builder
RUN xcaddy build v2.11.9 \
      --with github.com/hslatman/caddy-crowdsec-bouncer/http@v0.15.2 \
      --with github.com/hslatman/caddy-crowdsec-bouncer/appsec@v0.15.2 \
      --with github.com/mholt/caddy-ratelimit@5625512f24f6

FROM caddy:2.11.9-alpine@sha256:003a97808e781aa9f7e75cc2f43d34d461099031faf5e20faefb9f61126836f0
COPY --from=builder /usr/bin/caddy /usr/bin/caddy
SHELL ["/bin/ash", "-eo", "pipefail", "-c"]
# Fail the build if any of the three handlers is missing.
RUN test "$(caddy list-modules | grep -cE '^http\.handlers\.(crowdsec|appsec|rate_limit)$')" -eq 3
# Runs unprivileged; compose sets net.ipv4.ip_unprivileged_port_start=0 so
# ports 80/443 can be bound without CAP_NET_BIND_SERVICE.
USER 10002:10002
