#!/usr/bin/env bash
# Decrypt deploy/secrets/*.enc.env into tmpfs for docker compose.
#
#   deploy/scripts/decrypt-secrets.sh        (as the deploy user, or root)
#
# Output: /run/docmate/secrets/<name>.env, mode 0600, owned by the deploy
# user (docker compose reads env files client-side). /run is tmpfs on Ubuntu,
# so plaintext never touches the disk and disappears on reboot;
# docmate-secrets.service runs this again at boot. The directory itself is
# created at boot by /etc/tmpfiles.d/docmate.conf.
#
# Key: /etc/docmate/age/server.key (age identity, mode 0440 root:deploy).
# Never copied off the server and never stored in GitHub. Membership of the
# docker group is root-equivalent anyway, so the deploy user holding the key
# does not widen access.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
secrets_src="${SECRETS_SRC:-$here/../secrets}"
out_dir="${SECRETS_DIR:-/run/docmate/secrets}"
key_file="${SOPS_AGE_KEY_FILE:-/etc/docmate/age/server.key}"
owner="${DEPLOY_USER:-deploy}"

command -v sops >/dev/null || { echo "sops is not installed" >&2; exit 1; }
[[ -r "$key_file" ]] || { echo "age key not readable: $key_file" >&2; exit 1; }

case "$out_dir" in
  /run/*) ;;
  *) echo "refusing to write secrets outside /run (tmpfs): $out_dir" >&2; exit 1 ;;
esac

umask 077
if [[ $EUID -eq 0 ]]; then
  install -d -m 0700 -o "$owner" -g "$owner" "$out_dir"
else
  install -d -m 0700 "$out_dir"
fi

shopt -s nullglob
files=("$secrets_src"/*.enc.env)
[[ ${#files[@]} -gt 0 ]] || { echo "no *.enc.env files in $secrets_src" >&2; exit 1; }

for src in "${files[@]}"; do
  name="$(basename "$src" .enc.env)"
  dst="$out_dir/$name.env"
  tmp="$(mktemp "$out_dir/.$name.XXXXXX")"
  SOPS_AGE_KEY_FILE="$key_file" sops decrypt \
    --input-type dotenv --output-type dotenv "$src" > "$tmp"
  [[ $EUID -ne 0 ]] || chown "$owner:$owner" "$tmp"
  chmod 0600 "$tmp"
  mv -f "$tmp" "$dst"
  echo "decrypted $name"
done

# JSON credential files (e.g. vertex-sa.enc.json -> vertex-sa.json) are
# bind-mounted read-only into the api and worker containers, which run as
# uid 10001, so the file is handed to that uid (mode 0400). That needs root;
# docmate-secrets.service runs this script as root at boot.
app_uid="${APP_UID:-10001}"
json_files=("$secrets_src"/*.enc.json)
for src in "${json_files[@]}"; do
  name="$(basename "$src" .enc.json)"
  dst="$out_dir/$name.json"
  tmp="$(mktemp "$out_dir/.$name.XXXXXX")"
  SOPS_AGE_KEY_FILE="$key_file" sops decrypt \
    --input-type json --output-type json "$src" > "$tmp"
  if [[ $EUID -eq 0 ]]; then
    chown "$app_uid:$app_uid" "$tmp"
    chmod 0400 "$tmp"
  else
    echo "warning: not root, $name.json stays owned by $(id -un); uid $app_uid cannot read it" >&2
    chmod 0600 "$tmp"
  fi
  mv -f "$tmp" "$dst"
  echo "decrypted $name.json"
done
