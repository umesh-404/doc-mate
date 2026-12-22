#!/usr/bin/env bash
# Shared helpers for the backup scripts. Sourced, not executed.
# shellcheck disable=SC2034  # variables are used by the sourcing scripts

DOCMATE_ROOT="${DOCMATE_ROOT:-/srv/docmate}"
ENV_FILE="${ENV_FILE:-$DOCMATE_ROOT/deploy.env}"
RELEASE_DIR="${RELEASE_DIR:-$(readlink -f "$DOCMATE_ROOT/current")}"
COMPOSE=(docker compose -p docmate -f "$RELEASE_DIR/compose.prod.yml" --env-file "$ENV_FILE")
TEXTFILE_DIR="${TEXTFILE_DIR:-/var/lib/node_exporter/textfile}"

log() { printf '%s  %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
die() { log "ERROR: $*"; exit 1; }

# write_metric <file-stem> <lines...>: atomically replace a node-exporter
# textfile so a half-written file is never scraped.
write_metric() {
  local stem="$1"; shift
  mkdir -p "$TEXTFILE_DIR"
  local tmp
  tmp="$(mktemp "$TEXTFILE_DIR/.$stem.XXXXXX")"
  printf '%s\n' "$@" > "$tmp"
  chmod 0644 "$tmp"
  mv -f "$tmp" "$TEXTFILE_DIR/$stem.prom"
}

pgbr() {
  "${COMPOSE[@]}" exec -T -u postgres postgres pgbackrest --stanza=docmate "$@"
}
