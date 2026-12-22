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
