#!/usr/bin/env bash
# =============================================================================
# pgBackRest wrapper used by the systemd timers in deploy/systemd/.
#
#   backup.sh full|diff|incr [repo]   back up to repo 1 and 2 (or just <repo>)
#   backup.sh check                   archive + repo check (pgbackrest check)
#   backup.sh verify                  verify repository contents (weekly)
#   backup.sh metrics                 export backup age metrics for alerts
#   backup.sh info                    human-readable status
# =============================================================================
set -Eeuo pipefail
# shellcheck source=deploy/backup/lib.sh
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

cmd="${1:-}"; repo="${2:-}"

metrics() {
  local json
  json="$(pgbr --output=json info)"
  # Last successful backup stop time per repo and type, plus the newest
  # archived WAL segment presence. Parsed defensively: missing data -> 0.
  local out
  out="$(python3 - "$json" <<'PY'

import json, sys
data = json.loads(sys.argv[1])
latest = {}
for stanza in data:
    for b in stanza.get("backup", []):
        if b.get("error"):
            continue
        repo = (b.get("database") or {}).get("repo-key", 0)
        kind = b.get("type", "unknown")
        stop = (b.get("timestamp") or {}).get("stop", 0)
        key = (repo, kind)
        latest[key] = max(latest.get(key, 0), stop)
    status = (stanza.get("status") or {}).get("code", 99)
    print("# HELP docmate_pgbackrest_status_code pgBackRest stanza status code (0 = ok).")
    print("# TYPE docmate_pgbackrest_status_code gauge")
    print(f'docmate_pgbackrest_status_code{{stanza="{stanza.get("name","")}"}} {status}')
print("# HELP docmate_backup_last_success_timestamp_seconds Stop time of the newest good backup.")
print("# TYPE docmate_backup_last_success_timestamp_seconds gauge")
for (repo, kind), ts in sorted(latest.items()):
    print(f'docmate_backup_last_success_timestamp_seconds{{repo="{repo}",type="{kind}"}} {ts}')
PY
)"
  local lines
  mapfile -t lines <<<"$out"
  write_metric docmate_pgbackrest "${lines[@]}"
  # Piggy-backed host signal: unattended-upgrades never reboots by itself.
  write_metric docmate_host \
    "# HELP docmate_host_reboot_required 1 if installed updates need a reboot." \
    "# TYPE docmate_host_reboot_required gauge" \
    "docmate_host_reboot_required $([[ -f /var/run/reboot-required ]] && echo 1 || echo 0)"
}

case "$cmd" in
  full|diff|incr)
    repos=(1 2); [[ -n "$repo" ]] && repos=("$repo")
    rc=0
    for r in "${repos[@]}"; do
      log "pgbackrest $cmd backup -> repo$r"
      if pgbr --repo="$r" --type="$cmd" backup; then
        log "repo$r $cmd backup ok"
      else
        log "repo$r $cmd backup FAILED"; rc=1
      fi
    done
    metrics || log "WARNING: could not refresh backup metrics"
    exit "$rc"
    ;;
  check)  pgbr check ;;
  verify)
    for r in 1 2; do log "verify repo$r"; pgbr --repo="$r" verify; done
    ;;
  metrics) metrics ;;
  info)   pgbr info ;;
  *) echo "usage: $0 full|diff|incr [repo] | check | verify | metrics | info" >&2; exit 2 ;;
esac
