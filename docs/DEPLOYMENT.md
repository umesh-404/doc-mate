# Deployment: production on a VPS in India

Doc-mate runs as one Docker Compose stack on a single Ubuntu 24.04 VPS in an
Indian region, with a small "ops" VPS in a second Indian region for external
monitoring. Everything is provider-neutral: any provider that offers Ubuntu
24.04, an attachable block volume and S3-compatible object storage in India
works (for example E2E Networks or AWS ap-south-1 / ap-south-2).

Day-to-day operations, alerts, backups, restore and incident response are in
[RUNBOOK.md](RUNBOOK.md). Local development is in [DEVELOPMENT.md](DEVELOPMENT.md).

## Architecture

```
Internet ──443/80──► Caddy (TLS, HSTS, CrowdSec AppSec, rate limits; page CSP from web)
                       ├─ /api/*  ─► api (FastAPI, uvicorn)     ─┐   (app network, internal)
                       └─ /*      ─► web (Next.js standalone)    │ data network (internal)
                                                                 ├─► postgres 17 + pgvector
                     worker (Procrastinate, OCR) ────────────────┤    └─ pgBackRest ─► repo1 (local disk)
                     clamav (upload scanning) ◄──────────────────┘                  └► repo2 (offsite S3, encrypted)
                     object storage: provider S3 in India (documents) ──rclone──► offsite bucket

api, worker ──proxy network (internal)──► egress-proxy (Squid, allow-list) ──► Vertex asia-south1, Sarvam, S3

obs network (internal): otel-collector ─► OpenObserve (30 d hot, 400 d on S3)
                        GlitchTip (+ its own Postgres, Valkey), node-exporter, cAdvisor, postgres-exporter

Admin access: Tailscale only (SSH, OpenObserve, GlitchTip, CrowdSec LAPI). Ops VPS: Uptime Kuma.
```

| Piece | Where | Notes |
|---|---|---|
| Stack definition | `deploy/compose.prod.yml` | Eight networks: `edge` (Caddy only, internet-facing), `app` (internal; Caddy, web, api), `proxy` (internal; api, worker, egress-proxy), `data`, `obs`, `sec`, `edge-metrics` (internal; Caddy and the collector only), `egress` (no inter-container traffic). Only Caddy publishes ports. |
| Egress | `deploy/egress-proxy/` | Squid forward proxy. The api and worker have no direct internet route: `HTTPS_PROXY` sends their HTTPS through it, and it tunnels only to the hosts in `allowlist.txt` (Vertex `asia-south1`, its OAuth token endpoint, Sarvam, the S3 endpoint). |
| Edge | `deploy/caddy/` | Custom Caddy 2.11.9 build with CrowdSec bouncer + AppSec and rate limiting. |
| Database | `deploy/postgres/` | pgvector 1.0.0 on Postgres 17 with pgBackRest 2.60. Runs as uid 999 with no capabilities. |
| Telemetry | `deploy/otel/collector.yaml` | Masks Aadhaar, ABHA, mobile numbers, e-mail and tokens before export. |
| Backups | `deploy/backup/`, `deploy/systemd/` | Weekly full, daily diff to both repos, continuous WAL, monthly restore drill. |
| Host | `deploy/host/provision.sh` | Idempotent hardening for Ubuntu 24.04. |
| Secrets | `deploy/secrets/` | sops + age, decrypted only into tmpfs at deploy time. |
| CI/CD | `.github/workflows/` | CI, signed release images on GHCR, approved deploy over Tailscale. |
| Alerts | `deploy/observability/` | OpenObserve alert definitions; Uptime Kuma on the ops VPS (`deploy/ops/`). |

The browser talks to one origin: the web app is built with
`NEXT_PUBLIC_API_URL=/api`, Caddy strips `/api` and forwards to FastAPI, so
cookies are first-party and CORS is limited to `https://$DOMAIN`.

## Sizing

The defaults in `compose.prod.yml` assume 8 vCPU / 32 GB RAM, plus a separate
data volume of 200 GB or more (database, local backup repo, telemetry cache).
Memory limits: postgres 10 GB, worker 6 GB, api 3 GB, clamav 3 GB, OpenObserve
2 GB, GlitchTip 1.5 GB, web 1 GB, the rest small. On a smaller machine,
reduce `shared_buffers` / `effective_cache_size` in
`deploy/postgres/postgresql.conf` and the limits together.

## What the owner must provide

| Item | Used for |
|---|---|
| Provider account, VPS (Ubuntu 24.04, amd64) and block volume in an Indian region; small ops VPS in another Indian region | Hosting |
| Domain and DNS (A/AAAA to the VPS public IP) | `DOMAIN`, TLS |
| Four private S3 buckets in India: documents (versioned), documents-offsite (another region/provider, versioned), pgbackrest (another region/provider), telemetry | `app.env`, `backup.env`, `postgres.env`, `openobserve.env` |
| A scoped access key per bucket | as above |
| GitHub organisation with GHCR enabled | images `ghcr.io/<owner>/docmate-*` |
| Tailscale tailnet, tags `tag:docmate-prod` and `tag:ci`, ACLs, a federated identity (workload identity) client for GitHub Actions | admin access and deploys |
| age key pairs: one per admin, one for the server, one offline recovery key | secrets |
| SMTP account in India for alert e-mail | OpenObserve, GlitchTip, Uptime Kuma |
| LLM provider with in-India processing under a DPA | `app.env` (see [LLM.md](LLM.md)) |

## 1. Encrypted data volume

All patient data, backups, logs and Docker's own storage live on one
LUKS2-encrypted block volume mounted at `/srv/docmate`. `provision.sh` refuses
to run if `/srv/docmate` is not a dm-crypt mount. It never formats disks;
do this once by hand on the provider console (replace `/dev/vdb`):

```bash
sudo apt-get install -y cryptsetup
sudo cryptsetup luksFormat --type luks2 /dev/vdb          # store the passphrase in the password manager AND offline
sudo cryptsetup open /dev/vdb docmate-data
sudo mkfs.ext4 -L docmate-data /dev/mapper/docmate-data
sudo mkdir -p /srv/docmate
sudo mount /dev/mapper/docmate-data /srv/docmate
```

Unlocking after a reboot. Choose one:

- **Manual (default, strongest).** Add to `/etc/crypttab`:
  `docmate-data UUID=<uuid of /dev/vdb> none luks,noauto` and to `/etc/fstab`:
  `/dev/mapper/docmate-data /srv/docmate ext4 defaults,noauto,nofail 0 2`.
  After a reboot an admin connects over Tailscale (its state is on the root
  disk) and runs `sudo cryptsetup open /dev/vdb docmate-data && sudo mount /srv/docmate && sudo systemctl restart docker`.
  The service is down until someone does this; plan reboots in the
  maintenance window.
- **Network-bound (unattended).** Clevis on the VPS bound to a Tang server on
  the ops VPS (`clevis luks bind -d /dev/vdb tang '{"url":"http://<ops-tailnet-ip>"}'`).
  The volume unlocks only while the ops VPS is reachable over the tailnet.

Cloud-provider disk encryption is useful but does not replace LUKS: with LUKS
the provider never holds the key.

## 2. Provision the host

On the provider console (or an SSH session you will keep open), as root,
from a checkout of this repository:

```bash
git clone https://github.com/<owner>/doc-mate.git /root/doc-mate && cd /root/doc-mate
ADMIN_USER=<you> ADMIN_SSH_KEY="ssh-ed25519 AAAA... you@laptop" \
CI_DEPLOY_SSH_KEY="ssh-ed25519 AAAA... ci-deploy" \
FIREWALL_BOUNCER_KEY=<BOUNCER_KEY_firewall> \
TS_AUTHKEY=<one-off tagged auth key> \
  deploy/host/provision.sh
```

It installs and configures: SSH (keys only, group `sshusers`, no root, no
forwarding), Tailscale, nftables (host input: only Tailscale, WireGuard and
ICMP; SSH only on `tailscale0`), Docker Engine from Docker's repository
(`data-root` on the encrypted volume, log rotation, `live-restore`),
docker-rollout, sops, age and cosign (all checksum-verified), the CrowdSec
nftables bouncer, chrony against `samay1.nic.in`, `samay2.nic.in`,
`time.nplindia.org` and `time.nplindia.in` (CERT-In clock direction),
auditd rules, unattended security upgrades (no automatic reboot), sysctl
hardening, journald retention, the `/srv/docmate` layout and the systemd
units. It is safe to re-run after changing anything under `deploy/host/`.

The firewall is loaded only once Tailscale is up, so you cannot lock yourself
out by running it early. After it finishes, reconnect with
`ssh <you>@<hostname>` over the tailnet and set a sudo password
(`sudo passwd <you>` from the console session).

Also configure the provider's cloud firewall to allow inbound TCP 80, 443,
UDP 443 and UDP 41641 only.

### Tailscale ACLs (tailnet policy)

```jsonc
{
  "tagOwners": { "tag:docmate-prod": ["group:ops"], "tag:ci": ["group:ops"], "tag:docmate-ops": ["group:ops"] },
  "grants": [
    { "src": ["group:ops"], "dst": ["tag:docmate-prod", "tag:docmate-ops"], "ip": ["*"] },
    { "src": ["tag:ci"], "dst": ["tag:docmate-prod"], "ip": ["tcp:22"] },
    { "src": ["tag:docmate-ops"], "dst": ["tag:docmate-prod"], "ip": ["tcp:5080"] }
  ]
}
```

Admin UIs are published on the tailnet only, with HTTPS from Tailscale:

```bash
sudo tailscale serve --bg --https=5443 http://127.0.0.1:5080   # OpenObserve
sudo tailscale serve --bg --https=8443 http://127.0.0.1:8001   # GlitchTip
```

## 3. Secrets (sops + age)

Secrets are split per service so each container sees only its own:
`deploy/secrets/<name>.enc.env` → decrypted to `/run/docmate/secrets/<name>.env`
(tmpfs, mode 0600, owner `deploy`) by `deploy/scripts/decrypt-secrets.sh`,
which `deploy.sh` runs on every deploy and `docmate-secrets.service` at boot.
Plaintext never touches a disk. Templates: `deploy/secrets/*.env.example`.

| File | Consumers |
|---|---|
| `app` | api, worker, migrate, cli |
| `postgres` | postgres (superuser, app and monitor passwords, pgBackRest cipher passes and offsite S3 key) |
| `exporter`, `otel` | postgres-exporter, otel-collector (read-only monitor role, OpenObserve ingest credentials) |
| `openobserve`, `glitchtip`, `glitchtip-db` | observability services |
| `caddy`, `crowdsec` | bouncer keys (`CROWDSEC_BOUNCER_KEY` = `BOUNCER_KEY_caddy`) |
| `backup` | host rclone sync (documents bucket to offsite bucket) |
| `vertex-sa` (JSON) | api, worker: the Vertex AI service-account key. `deploy/secrets/vertex-sa.enc.json` is decrypted to `/run/docmate/secrets/vertex-sa.json`, owned by uid 10001, mode 0400, and bind-mounted read-only at `/run/secrets/vertex-sa.json`. Create it with `sops encrypt --input-type json --output-type json --filename-override vertex-sa.enc.json key.json > vertex-sa.enc.json && shred -u key.json`. The stack will not start without it. |

Key handling:

1. Each admin runs `age-keygen -o ~/.config/sops/age/keys.txt` on their own
   machine and shares only the public key (`age1...`).
2. On the server: `sudo age-keygen -o /etc/docmate/age/server.key && sudo chown root:deploy /etc/docmate/age/server.key && sudo chmod 0440 /etc/docmate/age/server.key`.
   Copy the printed public key. This private key never leaves the server.
3. Generate an offline recovery key on an air-gapped machine; print it, seal
   it, hand it to the hospital IT cell. It is the only way back if every admin
   key and the server are lost.
4. Put all public keys in `deploy/secrets/.sops.yaml`.
5. Create each file: `cp app.env.example app.env`, fill it in, then
   `sops encrypt --input-type dotenv --output-type dotenv --filename-override app.enc.env app.env > app.enc.env && shred -u app.env`.
   Edit later with `sops edit --input-type dotenv --output-type dotenv app.enc.env`.
   `.gitignore` in that directory blocks plaintext `*.env` files.
6. Adding or removing a person: edit `.sops.yaml`, then
   `for f in *.enc.env; do sops updatekeys -y "$f"; done`, commit, deploy.
   Rotate the underlying secrets as well when someone leaves (RUNBOOK,
   "Secret rotation").

Generate values with `openssl rand -hex 32` (tokens) or
`openssl rand -base64 48` (pgBackRest cipher passes). Store the two pgBackRest
cipher passes offline too: without them no backup can be restored.

## 4. Server configuration

`/srv/docmate/deploy.env` (created from `deploy/deploy.env.example` on first
provision) holds non-secret settings: `DOMAIN`, `ACME_EMAIL`,
`IMAGE_REGISTRY=ghcr.io/<owner>`, the infrastructure image tags
(`CADDY_IMAGE_TAG`, `POSTGRES_IMAGE_TAG`, bumped by hand so routine deploys
never restart the proxy or the database), sizing (`WEB_CONCURRENCY`,
`WORKER_CONCURRENCY`), upload limit (`MAX_UPLOAD_MB=25`,
`MAX_REQUEST_BODY=26MB`), and `COSIGN_IDENTITY_REGEXP`, which must name this
repository's release workflow so only images it signed are deployed.

## 5. CI/CD

| Workflow | Trigger | Does |
|---|---|---|
| `ci.yml` | push to main, PRs | ruff; `alembic upgrade head` + `alembic check` and pytest against `pgvector/pgvector:pg17`; frontend lint, typecheck, test, build; the real-stack Playwright run (pgvector service, migrations and seeds, uvicorn with `JOB_QUEUE_MODE=eager`, SeaweedFS for uploads, the Next standalone server, report and traces uploaded on failure); pip-audit; npm audit; gitleaks history scan; Trivy config/dependency scan; image build + Trivy image scan |
| `release.yml` | CI succeeded on a push to main | builds `docmate-{api,worker,web,caddy,postgres}`, pushes `:<sha>` and `:main` to GHCR, Trivy scan, SPDX SBOM, keyless cosign signature and SBOM attestation, build provenance |
| `deploy.yml` | Release succeeded, or manual (`sha`, `deploy`/`rollback`) | waits for approval on the `production` environment, joins the tailnet, streams `deploy/` to the server's forced command which runs `deploy.sh <sha>` |

Every action is pinned to a commit SHA and every job has explicit
least-privilege `permissions`. Gitleaks runs as the MIT-licensed CLI because
the gitleaks Action needs a licence key for organisation repositories.

GitHub settings for the `production` environment:

- Required reviewers (at least one person other than the author); deployment
  branches: `main` only.
- Secrets: `TS_OAUTH_CLIENT_ID`, `TS_AUDIENCE` (Tailscale federated identity
  with the `auth_keys` scope and tag `tag:ci`), `DEPLOY_SSH_KEY` (private half
  of `CI_DEPLOY_SSH_KEY`; generate with `ssh-keygen -t ed25519 -N '' -C ci-deploy`).
- Variables: `DOMAIN`, `DEPLOY_HOST` (tailnet name of the VPS),
  `DEPLOY_KNOWN_HOSTS` (output of `ssh-keyscan <tailnet-name>` run over the
  tailnet and checked against `/etc/ssh/ssh_host_ed25519_key.pub`).

The CI key's `authorized_keys` entry is
`restrict,command="/srv/docmate/bin/ci-deploy"`: whatever the client sends, it
can only deploy a given SHA, roll back, or print status.

## 6. What a deploy does

`deploy/deploy.sh <sha>` (also runnable by hand as `deploy` from
`/srv/docmate/releases/<sha>/`):

1. Takes a lock; verifies the cosign signatures of the api, worker and web
   images for that SHA against `COSIGN_IDENTITY_REGEXP`.
2. Decrypts secrets into tmpfs and pulls images.
3. Takes an incremental pgBackRest backup (restore point before migrations).
4. Runs `alembic upgrade head` in the one-shot `migrate` container, then grants
   the monitor role column-level read on the Procrastinate tables (no job
   arguments).
5. Reconciles infrastructure services and reloads Caddy.
6. Rolls out `api` and `web` with docker-rollout: starts a second container,
   waits for it to be healthy, drains the old one (its healthcheck turns red
   via `/tmp/drain` and Caddy stops picking it), then removes it. The worker
   gets the same treatment; the old worker finishes its current job (up to
   10 minutes).
7. Smoke-tests `https://$DOMAIN/api/health/ready` through Caddy.
8. Records the release in `/srv/docmate/state/`. If any step from migration
   onward fails, it redeploys the previous release automatically.

Migrations must be backward compatible with the previous release
(expand/contract): add columns and tables first, remove them in a later
release. The automatic rollback swaps images only; it never downgrades the
schema.

## 7. First deploy

1. Complete sections 1 to 4; commit the encrypted secrets and the real
   `.sops.yaml`; push to main and let CI and Release run.
2. Build tags for Caddy and Postgres are the same SHA: set `CADDY_IMAGE_TAG`
   and `POSTGRES_IMAGE_TAG` in `/srv/docmate/deploy.env`.
3. Approve the Deploy run. On the first run, `deploy.sh` starts Postgres (the
   first-boot script creates the app and monitor roles and enables `vector`)
   and creates the pgBackRest stanza.
4. Take the first full backups: `/srv/docmate/current/backup/backup.sh full`.
5. Enable the timers: re-run provisioning with `ENABLE_TIMERS=1`, or
   `sudo systemctl enable --now docmate-backup-{full,diff,check,verify,metrics}.timer docmate-objects-sync.timer docmate-restore-drill.timer`.
6. Create the first administrator:
   `docker compose -p docmate -f /srv/docmate/current/compose.prod.yml --env-file /srv/docmate/deploy.env --profile tools run --rm cli create-admin --email <email> --name "<name>"`.
7. GlitchTip: `docker compose ... exec glitchtip ./manage.py createsuperuser`,
   then create the project and put its DSN in `app.enc.env` if the backend
   reports errors to it.
8. OpenObserve: sign in over Tailscale, create an alert destination, then run
   `deploy/observability/apply-alerts.sh`.
9. Ops VPS: provision it, `docker compose -f deploy/ops/compose.ops.yml up -d`,
   and create the monitors listed in that file (including certificate expiry).
10. Run a restore drill by hand once:
    `/srv/docmate/current/backup/restore-drill.sh --repo 2`.

## Validation status of this configuration

Checked without a Docker daemon: `docker compose config` for both compose
files, `caddy validate` with the custom build, `otelcol-contrib validate` plus
a runtime redaction test, `hadolint` on all Dockerfiles, `shellcheck` on all
scripts, `actionlint` on all workflows, `nft -c`, `chronyd -p`, `sshd -t`,
`dockerd --validate`, `systemd-analyze verify`/`calendar`, Trivy config scan
and gitleaks. Not yet exercised end to end: image builds, container start-up
and the deploy, backup and restore scripts against running containers. Do a
full rehearsal on a staging VPS (synthetic data only) before go-live.
