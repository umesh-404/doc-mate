#!/usr/bin/env bash
# Create or update the OpenObserve alerts in alerts.json (idempotent, by name).
#
#   OO_URL=http://127.0.0.1:5080 OO_USER=ops@... OO_PASSWORD=... \
#   ALERT_DESTINATION=ops-email deploy/observability/apply-alerts.sh
#
# Create the destination first in the OpenObserve UI (Alerts > Destinations):
# e-mail via SMTP, or a webhook. Its name goes in ALERT_DESTINATION;
# ALERT_DESTINATION_WARNING (optional) receives severity=warning alerts.
set -Eeuo pipefail

: "${OO_URL:=http://127.0.0.1:5080}" "${OO_ORG:=default}"
: "${OO_USER:?}" "${OO_PASSWORD:?}" "${ALERT_DESTINATION:?}"
warn_dest="${ALERT_DESTINATION_WARNING:-$ALERT_DESTINATION}"
file="$(dirname "${BASH_SOURCE[0]}")/alerts.json"
api="$OO_URL/api/v2/$OO_ORG/alerts"
cred="$OO_USER:$OO_PASSWORD"

existing="$(curl -fsS -u "$cred" "$api")"
count="$(jq '.alerts | length' "$file")"
for i in $(seq 0 $((count - 1))); do
  alert="$(jq --arg crit "$ALERT_DESTINATION" --arg warn "$warn_dest" --arg org "$OO_ORG" \
    ".alerts[$i] | . + {org_id: \$org, enabled: true,
       destinations: [if .severity == \"warning\" then \$warn else \$crit end],
       context_attributes: {severity: .severity}} | del(.severity)" "$file")"
  name="$(jq -r .name <<<"$alert")"
  id="$(jq -r --arg n "$name" '.list[] | select(.name == $n) | .alert_id' <<<"$existing" | head -n1)"
  if [[ -n "$id" ]]; then
    curl -fsS -u "$cred" -X PUT -H 'Content-Type: application/json' --data "$alert" "$api/$id" >/dev/null
    echo "updated $name"
  else
    curl -fsS -u "$cred" -X POST -H 'Content-Type: application/json' --data "$alert" "$api?folder=default" >/dev/null
    echo "created $name"
  fi
done
