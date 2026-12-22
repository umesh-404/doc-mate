#!/usr/bin/env bash
# =============================================================================
# Doc-mate host provisioning for Ubuntu 24.04 LTS (idempotent; safe to re-run)
# =============================================================================
# Run as root from a checkout of this repository, on the provider console or
# an SSH session you will not lose (SSH moves to Tailscale-only at the end):
#
#   ADMIN_USER=asha ADMIN_SSH_KEY="ssh-ed25519 AAAA... asha@laptop" \
#   CI_DEPLOY_SSH_KEY="ssh-ed25519 AAAA... ci-deploy" \
#   FIREWALL_BOUNCER_KEY=<BOUNCER_KEY_firewall from crowdsec.enc.env> \
#   TS_AUTHKEY=tskey-auth-... \
#     deploy/host/provision.sh
#
# Optional:
#   TS_TAGS=tag:docmate-prod      tags advertised when joining the tailnet
#   ENABLE_TIMERS=1               enable backup timers (after the first deploy
#                                 and `backup.sh` stanza-create; see RUNBOOK)
#   ALLOW_UNENCRYPTED=1           skip the encrypted-volume check (test VMs only)
#
# What it does: packages, users and SSH hardening, Tailscale, nftables,
# CrowdSec firewall bouncer, chrony (NIC/NPL), auditd, unattended-upgrades,
# sysctl, journald retention, Docker (data-root on the encrypted volume) and
# the deploy tools (docker-rollout, sops, age, cosign), directory layout and
# systemd units. It never formats disks: see docs/DEPLOYMENT.md, "Encrypted
# data volume".
# =============================================================================
set -Eeuo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FILES="$HERE/files"
DEPLOY_DIR="$(cd "$HERE/.." && pwd)"
ROOT=/srv/docmate

# Pinned tool versions with SHA-256 of the linux/amd64 artefacts.
SOPS_VERSION=3.13.3
SOPS_SHA256=e5bec3346a873ae91d871550f3e698c1aad962aff462a080e40f25fde17fef6b
AGE_VERSION=1.4.0
AGE_SHA256=63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd
COSIGN_VERSION=3.1.7
COSIGN_SHA256=51c91de4d1a42872db0067b48518175e8cb08f6c1d53c21bdc8cb1c552f53afe
ROLLOUT_VERSION=0.14
ROLLOUT_SHA256=cdeaba6ae9eee3b0b606286e585bbda6787283d801a6ad6d9b9d2bc347fda05b

log()  { printf '\n==> %s\n' "$*"; }
warn() { printf 'WARNING: %s\n' "$*" >&2; }
die()  { printf 'ERROR: %s\n' "$*" >&2; exit 1; }

# install_file <src> <dest> <mode> [owner:group]; prints "changed" on change.
install_file() {
  local src="$1" dest="$2" mode="$3" owner="${4:-root:root}"
  if [[ -f "$dest" ]] && cmp -s "$src" "$dest"; then
    chmod "$mode" "$dest"; chown "$owner" "$dest"; return 1
  fi
  install -D -m "$mode" -o "${owner%:*}" -g "${owner#*:}" "$src" "$dest"
  echo "  updated $dest"
}

# fetch_verified <url> <sha256> <dest>
fetch_verified() {
  local url="$1" sum="$2" dest="$3" tmp
  tmp="$(mktemp)"
  curl -fsSL --retry 3 -o "$tmp" "$url"
  echo "$sum  $tmp" | sha256sum -c --quiet - || { rm -f "$tmp"; die "checksum mismatch for $url"; }
  install -D -m 0755 "$tmp" "$dest"
  rm -f "$tmp"
}

# ---------------------------------------------------------------------------
[[ $EUID -eq 0 ]] || die "run as root"
# shellcheck source=/dev/null
. /etc/os-release
[[ "${ID:-}" == ubuntu && "${VERSION_ID:-}" == "24.04" ]] || die "Ubuntu 24.04 required (found ${PRETTY_NAME:-unknown})"
[[ "$(dpkg --print-architecture)" == amd64 ]] || die "amd64 only (pinned binaries)"
: "${ADMIN_USER:?set ADMIN_USER}" "${ADMIN_SSH_KEY:?set ADMIN_SSH_KEY}"
export DEBIAN_FRONTEND=noninteractive

# --- encrypted data volume ---------------------------------------------------
log "checking that $ROOT is on an encrypted volume"
if mountpoint -q "$ROOT" && [[ "$(lsblk -no TYPE "$(findmnt -no SOURCE "$ROOT")" 2>/dev/null)" == crypt ]]; then
  echo "  $ROOT is a dm-crypt mount"
elif [[ "${ALLOW_UNENCRYPTED:-0}" == 1 ]]; then
  warn "$ROOT is NOT encrypted (ALLOW_UNENCRYPTED=1); never store patient data here"
  mkdir -p "$ROOT"
else
  die "$ROOT must be a mounted LUKS volume before provisioning (docs/DEPLOYMENT.md)"
fi

# --- packages ------------------------------------------------------------------
log "base packages"
apt-get update -q
apt-get install -y -q --no-install-recommends \
  ca-certificates curl gnupg jq rsync cryptsetup nftables chrony \
  auditd audispd-plugins unattended-upgrades apt-listchanges needrestart \
  python3 logrotate
apt-get purge -y -q systemd-timesyncd 2>/dev/null || true

# --- users ---------------------------------------------------------------------
log "users and groups"
getent group sshusers >/dev/null || groupadd --system sshusers
if ! id "$ADMIN_USER" >/dev/null 2>&1; then
  useradd --create-home --shell /bin/bash --groups sudo,sshusers "$ADMIN_USER"
  passwd -l "$ADMIN_USER" >/dev/null   # key-only; sudo uses a password set by the admin
  echo "  created $ADMIN_USER (set a sudo password: passwd $ADMIN_USER)"
fi
usermod -aG sudo,sshusers "$ADMIN_USER"
install -d -m 0700 -o "$ADMIN_USER" -g "$ADMIN_USER" "/home/$ADMIN_USER/.ssh"
ak="/home/$ADMIN_USER/.ssh/authorized_keys"
touch "$ak"; chown "$ADMIN_USER:$ADMIN_USER" "$ak"; chmod 0600 "$ak"
grep -qxF "$ADMIN_SSH_KEY" "$ak" || echo "$ADMIN_SSH_KEY" >> "$ak"

if ! id deploy >/dev/null 2>&1; then
  useradd --create-home --home-dir /home/deploy --shell /bin/bash deploy
  passwd -l deploy >/dev/null
fi
usermod -aG sshusers deploy
install -d -m 0700 -o deploy -g deploy /home/deploy/.ssh
dak=/home/deploy/.ssh/authorized_keys
touch "$dak"; chown deploy:deploy "$dak"; chmod 0600 "$dak"
if [[ -n "${CI_DEPLOY_SSH_KEY:-}" ]]; then
  line="restrict,command=\"$ROOT/bin/ci-deploy\" $CI_DEPLOY_SSH_KEY"
  grep -qxF "$line" "$dak" || echo "$line" >> "$dak"
else
  warn "CI_DEPLOY_SSH_KEY not set: CI cannot deploy until it is added"
fi

# --- directory layout -------------------------------------------------------------
log "directory layout under $ROOT"
install -d -m 0755 -o root -g root "$ROOT"
install -d -m 0750 -o deploy -g deploy "$ROOT/releases" "$ROOT/state" "$ROOT/bin" "$ROOT/logs" \
  "$ROOT/logs/deploy" "$ROOT/logs/restore-drill"
install -d -m 0755 -o root -g root "$ROOT/data" "$ROOT/docker"
for d in caddy/data caddy/config logs/caddy crowdsec/config crowdsec/data clamav \
         otelcol openobserve glitchtip-db pgdata pgbackrest pgbackrest-spool logs/pgbackrest; do
  install -d -m 0750 "$ROOT/data/$d"
done
# Ownership matches the user each container runs as.
chown -R 10002:10002 "$ROOT/data/caddy" "$ROOT/data/logs/caddy"
chown -R 10003:10003 "$ROOT/data/openobserve"
chown -R 999:999 "$ROOT/data/pgdata" "$ROOT/data/pgbackrest" "$ROOT/data/pgbackrest-spool" "$ROOT/data/logs/pgbackrest"
chmod 0755 "$ROOT/data/logs" "$ROOT/data/logs/caddy"   # read by crowdsec and the collector
install -d -m 0755 -o deploy -g deploy /var/lib/node_exporter /var/lib/node_exporter/textfile
install -d -m 0750 -o root -g deploy /etc/docmate /etc/docmate/age
install_file "$FILES/ci-deploy" "$ROOT/bin/ci-deploy" 0755 root:root || true
install_file "$FILES/tmpfiles-docmate.conf" /etc/tmpfiles.d/docmate.conf 0644 || true
systemd-tmpfiles --create /etc/tmpfiles.d/docmate.conf
if [[ ! -f /etc/docmate/age/server.key ]]; then
  warn "no age key at /etc/docmate/age/server.key; create it (docs/DEPLOYMENT.md, Secrets)"
fi
[[ -f "$ROOT/deploy.env" ]] || install -m 0640 -o deploy -g deploy "$DEPLOY_DIR/deploy.env.example" "$ROOT/deploy.env"

# --- sysctl, journald, auditd ---------------------------------------------------
log "kernel, journald and audit settings"
install_file "$FILES/sysctl-60-docmate.conf" /etc/sysctl.d/60-docmate.conf 0644 && sysctl --system >/dev/null || true
if install_file "$FILES/journald-docmate.conf" /etc/systemd/journald.conf.d/50-docmate.conf 0644; then
  systemctl restart systemd-journald
fi
if install_file "$FILES/audit.rules" /etc/audit/rules.d/50-docmate.rules 0640; then
  augenrules --load
fi
while IFS= read -r kv; do
  [[ "$kv" =~ ^[a-z_]+\ = ]] || continue
  key="${kv%% =*}"
  if grep -qE "^$key\s*=" /etc/audit/auditd.conf; then
    sed -i -E "s|^$key\s*=.*|$kv|" /etc/audit/auditd.conf
  else
    echo "$kv" >> /etc/audit/auditd.conf
  fi
done < "$FILES/auditd-docmate.conf"
systemctl enable --now auditd >/dev/null
service auditd reload >/dev/null 2>&1 || true

# --- time ------------------------------------------------------------------------
log "chrony -> NIC / NPL time servers"
if install_file "$FILES/chrony.conf" /etc/chrony/chrony.conf 0644; then
  systemctl restart chrony
fi
systemctl enable chrony >/dev/null

# --- automatic security updates --------------------------------------------------
log "unattended-upgrades"
install_file "$FILES/52docmate-unattended-upgrades" /etc/apt/apt.conf.d/52docmate-unattended-upgrades 0644 || true
install_file "$FILES/20auto-upgrades" /etc/apt/apt.conf.d/20auto-upgrades 0644 || true
systemctl enable --now unattended-upgrades >/dev/null

# --- Docker ------------------------------------------------------------------------
log "Docker Engine (official repository)"
install -d -m 0755 /etc/apt/keyrings
if [[ ! -s /etc/apt/keyrings/docker.asc ]]; then
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
fi
cat > /etc/apt/sources.list.d/docker.sources <<EOF
Types: deb
URIs: https://download.docker.com/linux/ubuntu
Suites: ${UBUNTU_CODENAME:-$VERSION_CODENAME}
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
EOF
daemon_changed=0
install_file "$FILES/daemon.json" /etc/docker/daemon.json 0644 && daemon_changed=1
apt-get update -q
apt-get install -y -q docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now docker >/dev/null
if [[ $daemon_changed -eq 1 ]]; then systemctl restart docker; fi
usermod -aG docker deploy
fetch_verified "https://raw.githubusercontent.com/wowu/docker-rollout/v${ROLLOUT_VERSION}/docker-rollout" \
  "$ROLLOUT_SHA256" /usr/local/lib/docker/cli-plugins/docker-rollout

# --- deploy tools ----------------------------------------------------------------
log "sops, age, cosign"
if [[ "$(sops --version 2>/dev/null || true)" != *"$SOPS_VERSION"* ]]; then
  fetch_verified "https://github.com/getsops/sops/releases/download/v${SOPS_VERSION}/sops-v${SOPS_VERSION}.linux.amd64" \
    "$SOPS_SHA256" /usr/local/bin/sops
fi
if [[ "$(age --version 2>/dev/null || true)" != *"$AGE_VERSION"* ]]; then
  tmpd="$(mktemp -d)"
  curl -fsSL -o "$tmpd/age.tgz" "https://github.com/FiloSottile/age/releases/download/v${AGE_VERSION}/age-v${AGE_VERSION}-linux-amd64.tar.gz"
  echo "$AGE_SHA256  $tmpd/age.tgz" | sha256sum -c --quiet - || die "age checksum mismatch"
  tar -xzf "$tmpd/age.tgz" -C "$tmpd"
  install -m 0755 "$tmpd/age/age" "$tmpd/age/age-keygen" /usr/local/bin/
  rm -rf "$tmpd"
fi
if [[ "$(cosign version 2>&1 || true)" != *"v$COSIGN_VERSION"* ]]; then
  fetch_verified "https://github.com/sigstore/cosign/releases/download/v${COSIGN_VERSION}/cosign-linux-amd64" \
    "$COSIGN_SHA256" /usr/local/bin/cosign
fi

# --- Tailscale -----------------------------------------------------------------------
log "Tailscale"
if ! command -v tailscale >/dev/null; then
  curl -fsSL "https://pkgs.tailscale.com/stable/ubuntu/${VERSION_CODENAME}.noarmor.gpg" \
    -o /usr/share/keyrings/tailscale-archive-keyring.gpg
  chmod 0644 /usr/share/keyrings/tailscale-archive-keyring.gpg
  curl -fsSL "https://pkgs.tailscale.com/stable/ubuntu/${VERSION_CODENAME}.tailscale-keyring.list" \
    -o /etc/apt/sources.list.d/tailscale.list
  chmod 0644 /etc/apt/sources.list.d/tailscale.list
  apt-get update -q
  apt-get install -y -q tailscale
fi
systemctl enable --now tailscaled >/dev/null
if ! tailscale status >/dev/null 2>&1; then
  if [[ -n "${TS_AUTHKEY:-}" ]]; then
    tailscale up --auth-key="$TS_AUTHKEY" --advertise-tags="${TS_TAGS:-tag:docmate-prod}" \
      --hostname="$(hostname -s)"
  else
    warn "Tailscale not logged in: run 'tailscale up --advertise-tags=tag:docmate-prod' BEFORE closing this session"
  fi
fi

# --- CrowdSec firewall bouncer ----------------------------------------------------------
log "CrowdSec firewall bouncer (nftables)"
if [[ ! -f /etc/apt/keyrings/crowdsec_crowdsec-archive-keyring.gpg ]]; then
  curl -fsSL https://packagecloud.io/crowdsec/crowdsec/gpgkey \
    | gpg --dearmor > /etc/apt/keyrings/crowdsec_crowdsec-archive-keyring.gpg
fi
echo "deb [signed-by=/etc/apt/keyrings/crowdsec_crowdsec-archive-keyring.gpg] https://packagecloud.io/crowdsec/crowdsec/any any main" \
  > /etc/apt/sources.list.d/crowdsec_crowdsec.list
apt-get update -q
apt-get install -y -q crowdsec-firewall-bouncer-nftables
if [[ -n "${FIREWALL_BOUNCER_KEY:-}" ]]; then
  tmpf="$(mktemp)"
  sed "s|__FIREWALL_BOUNCER_KEY__|$FIREWALL_BOUNCER_KEY|" "$FILES/crowdsec-firewall-bouncer.yaml" > "$tmpf"
  if install_file "$tmpf" /etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml 0600; then
    systemctl restart crowdsec-firewall-bouncer || warn "bouncer restart failed (LAPI starts with the stack)"
  fi
  rm -f "$tmpf"
  systemctl enable crowdsec-firewall-bouncer >/dev/null
else
  warn "FIREWALL_BOUNCER_KEY not set: host bouncer left unconfigured"
fi

# --- systemd units ------------------------------------------------------------------
log "Doc-mate systemd units"
for unit in "$DEPLOY_DIR"/systemd/*.service "$DEPLOY_DIR"/systemd/*.timer; do
  install_file "$unit" "/etc/systemd/system/$(basename "$unit")" 0644 || true
done
systemctl daemon-reload
systemctl enable docmate-secrets.service >/dev/null
if [[ "${ENABLE_TIMERS:-0}" == 1 ]]; then
  systemctl enable --now docmate-backup-full.timer docmate-backup-diff.timer \
    docmate-backup-check.timer docmate-backup-verify.timer docmate-backup-metrics.timer \
    docmate-objects-sync.timer docmate-restore-drill.timer
fi

# --- SSH (last: may move SSH off the public interface) ------------------------------
log "SSH hardening"
install_file "$FILES/sshd-10-docmate.conf" /etc/ssh/sshd_config.d/10-docmate.conf 0644 || true
sshd -t || die "sshd config test failed; not reloading"
systemctl try-reload-or-restart ssh.service

log "firewall (nftables)"
if ! ip link show tailscale0 >/dev/null 2>&1 || ! tailscale status >/dev/null 2>&1; then
  warn "Tailscale is not up: NOT loading the firewall, it would lock SSH out. Re-run after 'tailscale up'."
else
  install_file "$FILES/nftables.conf" /etc/nftables.conf 0755 || true
  nft -c -f /etc/nftables.conf
  nft -f /etc/nftables.conf
  systemctl enable nftables >/dev/null
  echo "  SSH is now reachable only over Tailscale: ssh $ADMIN_USER@$(hostname -s)"
fi

log "done. Next: docs/DEPLOYMENT.md, 'First deploy'"
