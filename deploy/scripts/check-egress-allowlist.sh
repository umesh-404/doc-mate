#!/usr/bin/env bash
# Check that the object-storage host (S3_ENDPOINT in app.env) is allowed by
# the egress proxy's allow-list, using Squid dstdomain rules: an entry matches
# the host exactly, and an entry with a leading dot also matches the bare
# domain and every subdomain.
#
#   check-egress-allowlist.sh <app.env> <allowlist.txt>
#
# Exit 0 when allowed, 1 when not, 2 on bad input.
set -euo pipefail

env_file="${1:?usage: $0 <app.env> <allowlist.txt>}"
list_file="${2:?usage: $0 <app.env> <allowlist.txt>}"
[[ -r "$env_file" ]] || { echo "cannot read $env_file" >&2; exit 2; }
[[ -r "$list_file" ]] || { echo "cannot read $list_file" >&2; exit 2; }

endpoint="$(sed -n 's/^S3_ENDPOINT=//p' "$env_file" | tail -n 1 | tr -d '"'"'"'\r')"
[[ -n "$endpoint" ]] || { echo "S3_ENDPOINT is not set in $env_file" >&2; exit 2; }

# scheme://[user@]host[:port][/path] -> host, lower case
host="${endpoint#*://}"
host="${host%%/*}"
host="${host##*@}"
host="${host%%:*}"
host="$(printf '%s' "$host" | tr '[:upper:]' '[:lower:]')"
[[ -n "$host" ]] || { echo "cannot parse a host from S3_ENDPOINT" >&2; exit 2; }

while IFS= read -r line; do
  entry="$(printf '%s' "${line%%#*}" | tr -d '[:space:]' | tr '[:upper:]' '[:lower:]')"
  [[ -n "$entry" ]] || continue
  if [[ "$entry" == .* ]]; then
    if [[ "$host" == "${entry#.}" || "$host" == *"$entry" ]]; then
      echo "egress allow-list covers object storage host $host ($entry)"
      exit 0
    fi
  elif [[ "$host" == "$entry" ]]; then
    echo "egress allow-list covers object storage host $host"
    exit 0
  fi
done < "$list_file"

echo "object storage host $host is not in $list_file; add it and redeploy" >&2
exit 1
