#!/usr/bin/env bash
# =============================================================================
# Doc-mate production deploy: deploy.sh <git-sha> [--no-rollback]
# =============================================================================
# Run as the `deploy` user on the VPS, from the release directory that the CI
# job copied to /srv/docmate/releases/<sha>/ (this file's directory).
#
#   1. verify cosign signatures of the api/worker/web images for <sha>
#   2. decrypt secrets into tmpfs
#   3. pull images
#   4. take a quick incremental backup to repo1 (pre-migration restore point)
#   5. run migrations (one-shot `migrate` container, new image)
#   6. bring infrastructure services to their declared state
#   7. zero-downtime rollout of api and web (docker rollout), then worker
#   8. smoke-test /api/health/ready through Caddy
#   9. record the release; on any failure after step 5, redeploy the previous
#      release automatically (images only: schema changes are expand/contract,
#      so the previous code runs against the new schema)
# =============================================================================
set -Eeuo pipefail

usage() { echo "usage: $0 <git-sha> [--no-rollback]" >&2; exit 2; }
[[ $# -ge 1 ]] || usage
SHA="$1"; shift
ROLLBACK=1
for arg in "$@"; do
  case "$arg" in
    --no-rollback) ROLLBACK=0 ;;
    *) usage ;;
  esac
done
[[ "$SHA" =~ ^[0-9a-f]{40}$ ]] || { echo "expected a full 40-character commit SHA" >&2; exit 2; }

DOCMATE_ROOT="${DOCMATE_ROOT:-/srv/docmate}"
RELEASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_FILE="${ENV_FILE:-$DOCMATE_ROOT/deploy.env}"
STATE_DIR="$DOCMATE_ROOT/state"
LOG_DIR="$DOCMATE_ROOT/logs/deploy"
COMPOSE=(docker compose -p docmate -f "$RELEASE_DIR/compose.prod.yml" --env-file "$ENV_FILE")
ROLLOUT=(docker rollout -p docmate -f "$RELEASE_DIR/compose.prod.yml" --env-file "$ENV_FILE")

mkdir -p "$STATE_DIR" "$LOG_DIR"
exec > >(tee -a "$LOG_DIR/$(date -u +%Y%m%dT%H%M%SZ)-${SHA:0:12}.log") 2>&1

log() { printf '%s  %s\n' "$(date -u +%H:%M:%S)" "$*"; }
die() { log "ERROR: $*"; exit 1; }

# One deploy at a time.
exec 9>"$STATE_DIR/deploy.lock"
flock -n 9 || die "another deploy is running"

[[ -r "$ENV_FILE" ]] || die "missing $ENV_FILE (copy deploy.env.example)"
set -a
# shellcheck source=/dev/null
. "$ENV_FILE"
set +a
export IMAGE_TAG="$SHA"
: "${IMAGE_REGISTRY:?}" "${DOMAIN:?}"
SMOKE_URL="${SMOKE_URL:-https://$DOMAIN/api/health/ready}"
PREVIOUS_SHA="$(cat "$STATE_DIR/current_sha" 2>/dev/null || true)"

MIGRATED=0
on_error() {
  local rc=$?
  log "deploy of ${SHA:0:12} failed (exit $rc)"
  if [[ $ROLLBACK -eq 1 && $MIGRATED -eq 1 && -n "$PREVIOUS_SHA" && "$PREVIOUS_SHA" != "$SHA" \
        && -x "$DOCMATE_ROOT/releases/$PREVIOUS_SHA/deploy.sh" ]]; then
    log "rolling back to ${PREVIOUS_SHA:0:12}"
    flock -u 9
    if "$DOCMATE_ROOT/releases/$PREVIOUS_SHA/deploy.sh" "$PREVIOUS_SHA" --no-rollback; then
      log "rollback to ${PREVIOUS_SHA:0:12} succeeded"
    else
      log "ROLLBACK FAILED: follow docs/RUNBOOK.md 'Manual rollback'"
    fi
  fi
  exit "$rc"
}
trap on_error ERR

log "deploying ${SHA:0:12} (previous: ${PREVIOUS_SHA:0:12})"

# --- 1. signatures ------------------------------------------------------------
if [[ "${VERIFY_SIGNATURES:-true}" == "true" ]]; then
  : "${COSIGN_IDENTITY_REGEXP:?set COSIGN_IDENTITY_REGEXP in deploy.env}"
  for img in api worker web; do
    log "verifying signature: docmate-$img:${SHA:0:12}"
    cosign verify \
      --certificate-identity-regexp "$COSIGN_IDENTITY_REGEXP" \
      --certificate-oidc-issuer https://token.actions.githubusercontent.com \
      "$IMAGE_REGISTRY/docmate-$img:$SHA" > /dev/null
  done
fi

# --- 2. secrets ---------------------------------------------------------------
log "decrypting secrets into ${SECRETS_DIR:-/run/docmate/secrets}"
"$RELEASE_DIR/scripts/decrypt-secrets.sh"

# The api and worker reach object storage only through egress-proxy. A storage
# host missing from the allow-list would pass the deploy and then fail every
# upload with 502, so refuse to deploy instead.
"$RELEASE_DIR/scripts/check-egress-allowlist.sh" \
  "${SECRETS_DIR:-/run/docmate/secrets}/app.env" "$RELEASE_DIR/egress-proxy/allowlist.txt" \
  || die "object storage host is not in egress-proxy/allowlist.txt"

# --- 3. images ----------------------------------------------------------------
log "pulling images"
"${COMPOSE[@]}" pull --quiet api worker web
"${COMPOSE[@]}" --profile tools pull --quiet migrate

# --- 4. restore point -----------------------------------------------------------
if grep -qx postgres <<<"$("${COMPOSE[@]}" ps --status running --services 2>/dev/null)"; then
  if [[ "${PRE_MIGRATION_BACKUP:-true}" == "true" ]]; then
    log "pre-migration incremental backup (repo1)"
    "${COMPOSE[@]}" exec -T -u postgres postgres \
      pgbackrest --stanza=docmate --repo=1 --type=incr backup \
      || log "WARNING: pre-migration backup failed; continuing (check pgbackrest info)"
  fi
else
  log "starting postgres"
  "${COMPOSE[@]}" up -d --wait postgres
  # Idempotent: succeeds when the stanza already exists and matches.
  "${COMPOSE[@]}" exec -T -u postgres postgres pgbackrest --stanza=docmate stanza-create
fi

# --- 5. migrations --------------------------------------------------------------
log "running migrations"
MIGRATED=1
"${COMPOSE[@]}" --profile tools run --rm migrate

# Column-level read access for queue metrics (no job arguments, no PHI).
"${COMPOSE[@]}" exec -T -u postgres postgres psql -v ON_ERROR_STOP=1 -d docmate -q <<'SQL'
DO $$
BEGIN
  IF to_regclass('public.procrastinate_jobs') IS NOT NULL THEN
    GRANT SELECT (id, queue_name, status, scheduled_at) ON procrastinate_jobs TO pg_exporter;
  END IF;
  IF to_regclass('public.procrastinate_events') IS NOT NULL THEN
    GRANT SELECT (job_id, type, at) ON procrastinate_events TO pg_exporter;
  END IF;
END $$;
SQL

# --- 6. infrastructure ------------------------------------------------------------
log "reconciling infrastructure services"
"${COMPOSE[@]}" up -d --remove-orphans --wait \
  crowdsec caddy egress-proxy clamav postgres postgres-exporter \
  otel-collector openobserve glitchtip glitchtip-db valkey node-exporter cadvisor
# The Caddyfile is a bind mount: reload picks up edits without dropping
# connections (no-op when unchanged).
"${COMPOSE[@]}" exec -T caddy caddy reload --config /etc/caddy/Caddyfile --force
# Same for the egress allow-list: reconfigure keeps open tunnels.
"${COMPOSE[@]}" exec -T egress-proxy /usr/sbin/squid-gnutls -f /etc/squid/squid.conf -k reconfigure

# --- 7. rollout -------------------------------------------------------------------
for svc in api web; do
  log "rolling out $svc"
  "${ROLLOUT[@]}" --timeout 180 --wait-after-healthy 5 "$svc"
done
# The worker has no HTTP probe: start the new one, give it 20s to boot, then
# stop the old one, which finishes its current job within stop_grace_period.
log "rolling out worker"
"${ROLLOUT[@]}" --wait 20 worker

# --- 8. smoke test ----------------------------------------------------------------
log "smoke test: $SMOKE_URL"
ok=0
for _ in $(seq 1 24); do
  if curl -fsS --max-time 10 --resolve "$DOMAIN:443:127.0.0.1" "$SMOKE_URL" > /dev/null; then
    ok=1; break
  fi
  sleep 5
done
[[ $ok -eq 1 ]] || die "smoke test failed: $SMOKE_URL"

# --- 9. record --------------------------------------------------------------------
if [[ -n "$PREVIOUS_SHA" && "$PREVIOUS_SHA" != "$SHA" ]]; then
  echo "$PREVIOUS_SHA" > "$STATE_DIR/previous_sha"
fi
echo "$SHA" > "$STATE_DIR/current_sha"
ln -sfn "$RELEASE_DIR" "$DOCMATE_ROOT/current"
printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$SHA" >> "$STATE_DIR/history"

# Keep the last 10 release directories.
find "$DOCMATE_ROOT/releases" -mindepth 1 -maxdepth 1 -type d -printf '%T@ %p\n' \
  | sort -rn | tail -n +11 | cut -d' ' -f2- | while read -r old; do
      [[ "$(readlink -f "$DOCMATE_ROOT/current")" == "$old" ]] || rm -rf -- "$old"
    done

docker image prune -f --filter "until=168h" > /dev/null || true
log "deployed ${SHA:0:12}"
