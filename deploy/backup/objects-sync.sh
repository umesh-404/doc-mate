#!/usr/bin/env bash
# =============================================================================
# Nightly copy of the document bucket to the offsite bucket (another Indian
# region or provider) with rclone. Files deleted or overwritten at the source
# are moved under deleted/<date>/ in the offsite bucket instead of being lost;
# enable versioning plus a lifecycle rule on the offsite bucket as well.
#
# Remotes come from /run/docmate/secrets/backup.env (RCLONE_CONFIG_SRC_* and
# RCLONE_CONFIG_DST_*, see deploy/secrets/backup.env.example).
# =============================================================================
set -Eeuo pipefail
# shellcheck source=deploy/backup/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

SECRETS_DIR="${SECRETS_DIR:-/run/docmate/secrets}"
BACKUP_ENV="$SECRETS_DIR/backup.env"
RCLONE_IMAGE="${RCLONE_IMAGE:-rclone/rclone:1.76.1@sha256:62dae32d3bf7a5d665b6bdb184ae8a154f94a4ef3481de0172d9f25768166134}"
[[ -r "$BACKUP_ENV" ]] || die "missing $BACKUP_ENV (run decrypt-secrets.sh)"

set -a
# shellcheck source=/dev/null
. "$BACKUP_ENV"
set +a
: "${SRC_BUCKET:?}" "${DST_BUCKET:?}"

stamp="$(date -u +%Y-%m-%d)"
log "rclone sync src:$SRC_BUCKET -> dst:$DST_BUCKET/current"
start=$(date +%s)
docker run --rm --read-only --network bridge \
  --security-opt no-new-privileges:true --cap-drop ALL \
  --env-file "$BACKUP_ENV" --tmpfs /tmp:size=64m \
  "$RCLONE_IMAGE" sync \
    "src:$SRC_BUCKET" "dst:$DST_BUCKET/current" \
    --backup-dir "dst:$DST_BUCKET/deleted/$stamp" \
    --checksum --fast-list --transfers 8 --checkers 16 \
    --s3-no-check-bucket --stats-one-line --stats 60s -v
end=$(date +%s)

write_metric docmate_objects_sync \
  "# HELP docmate_objects_sync_last_success_timestamp_seconds Last successful offsite object sync." \
  "# TYPE docmate_objects_sync_last_success_timestamp_seconds gauge" \
  "docmate_objects_sync_last_success_timestamp_seconds $end" \
  "# HELP docmate_objects_sync_duration_seconds Duration of the last offsite object sync." \
  "# TYPE docmate_objects_sync_duration_seconds gauge" \
  "docmate_objects_sync_duration_seconds $((end - start))"
log "object sync done in $((end - start))s"
