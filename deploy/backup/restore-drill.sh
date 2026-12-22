#!/usr/bin/env bash
# =============================================================================
# Restore drill: prove the backups restore, without touching production.
#
#   restore-drill.sh [--repo 1|2] [--target 'YYYY-MM-DD HH:MM:SS+05:30']
#
# Restores the latest backup (or a point in time) from the chosen pgBackRest
# repository (default 2 = offsite) into a throwaway volume, starts it in a
# scratch container with archiving OFF and no listening TCP socket, waits for
# recovery to finish, then compares row counts per table with production and
# writes a report plus node-exporter metrics. Run monthly by
# docmate-restore-drill.timer; the report is evidence for audits.
# =============================================================================
set -Eeuo pipefail
# shellcheck source=deploy/backup/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

repo=2; target=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --repo) repo="$2"; shift 2 ;;
    --target) target="$2"; shift 2 ;;
    *) echo "usage: $0 [--repo 1|2] [--target TIMESTAMP]" >&2; exit 2 ;;
  esac
done
[[ "$repo" == 1 || "$repo" == 2 ]] || die "--repo must be 1 or 2"

set -a
# shellcheck source=/dev/null
. "$ENV_FILE"
set +a
SECRETS_DIR="${SECRETS_DIR:-/run/docmate/secrets}"
DATA_ROOT="${DATA_ROOT:-/srv/docmate/data}"
image="$IMAGE_REGISTRY/docmate-postgres:$POSTGRES_IMAGE_TAG"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
name="docmate-drill-$stamp"
report_dir="$DOCMATE_ROOT/logs/restore-drill"
report="$report_dir/$stamp.md"
mkdir -p "$report_dir"
start=$(date +%s)

cleanup() {
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker volume rm -f "$name" >/dev/null 2>&1 || true
}
trap cleanup EXIT

fail() {
  write_metric docmate_restore_drill \
    "# HELP docmate_restore_drill_success 1 if the last restore drill passed." \
    "# TYPE docmate_restore_drill_success gauge" \
    "docmate_restore_drill_success 0"
  die "$*"
}
trap 'fail "restore drill failed at line $LINENO"' ERR

pg_env=(--env-file "$SECRETS_DIR/postgres.env" -e "PGBACKREST_REPO=$repo")
restore_opts=(--stanza=docmate --archive-mode=off)
if [[ -n "$target" ]]; then
  restore_opts+=(--type=time "--target=$target" --target-action=promote)
fi

log "restoring repo$repo ${target:+to $target }into volume $name"
docker volume create "$name" >/dev/null
# The volume lives under Docker's data-root, which is on the encrypted mount.
# A new named volume inherits the image's postgres-owned data directory.
docker run --rm --network bridge -u postgres "${pg_env[@]}" \
  -v "$name:/var/lib/postgresql/data" \
  --entrypoint bash "$image" -ec '
    chmod 0700 /var/lib/postgresql/data
    exec pgbackrest "$@"' _ "${restore_opts[@]}" restore

log "starting scratch server"
docker run -d --name "$name" --network bridge "${pg_env[@]}" \
  -v "$name:/var/lib/postgresql/data" --tmpfs /var/run/postgresql \
  --shm-size 256m "$image" \
  postgres -c config_file=/etc/postgresql/postgresql.conf \
    -c archive_mode=off -c listen_addresses='' \
    -c shared_buffers=512MB -c effective_cache_size=1GB \
    -c maintenance_work_mem=128MB >/dev/null

psql_drill() { docker exec -u postgres "$name" psql -XAtq -d docmate -c "$1"; }

for _ in $(seq 1 360); do
  if [[ "$(psql_drill 'select pg_is_in_recovery()' 2>/dev/null || true)" == "f" ]]; then
    break
  fi
  sleep 5
done
[[ "$(psql_drill 'select pg_is_in_recovery()')" == "f" ]] \
  || fail "scratch server did not finish recovery within 30 minutes"

count_sql="select format('%s %s', c.relname, (xpath('/row/n/text()', query_to_xml(format('select count(*) as n from public.%I', c.relname), false, true, '')))[1]::text)
  from pg_class c join pg_namespace n on n.oid = c.relnamespace
  where n.nspname = 'public' and c.relkind in ('r','p') order by 1"

mapfile -t drill_counts < <(psql_drill "$count_sql")
mapfile -t prod_counts < <("${COMPOSE[@]}" exec -T -u postgres postgres psql -XAtq -d docmate -c "$count_sql")
restored_to="$(psql_drill "select coalesce(max(created_at)::text, 'n/a') from audit_logs" 2>/dev/null || echo n/a)"
ext_ok="$(psql_drill "select count(*) from pg_extension where extname = 'vector'")"
end=$(date +%s)

[[ ${#drill_counts[@]} -gt 0 ]] || fail "restored database has no tables"
[[ "$ext_ok" == "1" ]] || fail "pgvector extension missing in restored database"

{
  echo "# Restore drill $stamp"
  echo
  echo "- Repository: repo$repo"
  echo "- Target: ${target:-latest}"
  echo "- Image: $image"
  echo "- Duration: $((end - start)) s (restore + WAL replay)"
  echo "- Newest audit_logs row in restored copy: $restored_to"
  echo
  echo "| table | restored rows | production rows now |"
  echo "|---|---:|---:|"
  declare -A prod=()
  for line in "${prod_counts[@]}"; do prod["${line% *}"]="${line##* }"; done
  for line in "${drill_counts[@]}"; do
    t="${line% *}"; n="${line##* }"
    echo "| $t | $n | ${prod[$t]:-missing} |"
  done
  echo
  echo "Production keeps changing after the backup, so production counts are"
  echo "expected to be equal or higher. A restored count far below production"
  echo "means WAL archiving is behind: check 'backup.sh info'."
} > "$report"

write_metric docmate_restore_drill \
  "# HELP docmate_restore_drill_success 1 if the last restore drill passed." \
  "# TYPE docmate_restore_drill_success gauge" \
  "docmate_restore_drill_success 1" \
  "# HELP docmate_restore_drill_last_success_timestamp_seconds Time of the last passing restore drill." \
  "# TYPE docmate_restore_drill_last_success_timestamp_seconds gauge" \
  "docmate_restore_drill_last_success_timestamp_seconds $end" \
  "# HELP docmate_restore_drill_duration_seconds Restore plus recovery time (RTO evidence)." \
  "# TYPE docmate_restore_drill_duration_seconds gauge" \
  "docmate_restore_drill_duration_seconds $((end - start))"

log "restore drill passed in $((end - start))s; report: $report"
