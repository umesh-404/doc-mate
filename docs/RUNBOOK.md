# Doc-mate operations runbook

For the production stack described in [DEPLOYMENT.md](DEPLOYMENT.md). Keep a
printed copy of sections 1, 8 and the "PITR" procedure with the on-call kit:
they are needed when the system itself is down.

Conventions used below:

```bash
# on the VPS, as an admin over Tailscale
dc() { docker compose -p docmate -f /srv/docmate/current/compose.prod.yml --env-file /srv/docmate/deploy.env "$@"; }
B=/srv/docmate/current/backup
```

All times are IST unless marked UTC. Server clocks and logs are UTC.

## 1. Ownership and contacts

Fill in before go-live and review quarterly.

| Role | Name | Phone | E-mail |
|---|---|---|---|
| Service owner | | | |
| On-call primary / secondary | | | |
| CERT-In point of contact (designated under the 2022 Directions) | | | |
| Hospital IT nodal officer | | | |
| Data Protection Officer / grievance officer | | | |
| VPS provider support (account id, support PIN) | | | |
| Object storage provider support | | | |
| LLM provider support (DPA reference) | | | |

Escalation: on-call → service owner (15 min) → DPO and hospital nodal officer
for anything touching patient data (immediately, see section 8).

## 2. Environments and access

| Environment | Data | Access |
|---|---|---|
| Production VPS (`tag:docmate-prod`) | real patient data | Tailscale only; SSH as named admin users |
| Staging VPS (optional) | synthetic data only | same tooling, separate secrets and buckets |
| Ops VPS (`tag:docmate-ops`) | none | Uptime Kuma |

- SSH: `ssh <you>@<prod-tailnet-name>`; password login and root login are
  disabled; port 22 is closed on the public interface.
- Admin UIs (tailnet only): OpenObserve `https://<prod>.<tailnet>.ts.net:5443`,
  GlitchTip `:8443`, Uptime Kuma on the ops VPS.
- **Break-glass** (Tailscale down or misconfigured): use the provider's web
  serial console, log in as the admin user (sudo password from the password
  manager), fix Tailscale (`sudo tailscale up`), or temporarily allow SSH from
  a single IP: `sudo nft add rule inet docmate input ip saddr <your-ip> tcp dport 22 accept`
  (gone on the next `nft -f /etc/nftables.conf`). Record every break-glass use
  in the incident register.
- **Joiner:** add their age public key (DEPLOYMENT section 3), add to the
  Tailscale `group:ops`, add their SSH key with `provision.sh` (`ADMIN_USER`,
  `ADMIN_SSH_KEY`), give the OpenObserve / GlitchTip accounts they need.
- **Leaver:** remove from the tailnet first, delete the Linux user
  (`sudo userdel -r <name>`), remove their age key and run `sops updatekeys`,
  then rotate every secret they could read (section 7, "Secret rotation").
- Quarterly access review: tailnet members, `getent group sshusers sudo docker`,
  OpenObserve/GlitchTip users, GitHub environment reviewers. Keep the record.

## 3. Provisioning a fresh server (target under 2 hours)

Used for first setup and for disaster recovery onto a new VPS.

1. Order the VPS and data volume in an Indian region; set the provider
   firewall (TCP 80/443, UDP 443, UDP 41641 inbound).
2. Create and mount the LUKS volume (DEPLOYMENT section 1).
3. Run `deploy/host/provision.sh` (DEPLOYMENT section 2).
4. Create `/etc/docmate/age/server.key`; add its public key to `.sops.yaml`,
   `sops updatekeys` all files, commit. For DR, the existing admins re-encrypt
   to the new server key.
5. Fill `/srv/docmate/deploy.env`.
6. DR only: restore the database before the first deploy (section 5, "Restore
   onto a new server").
7. Run the Deploy workflow (or `deploy.sh <sha>` by hand from an unpacked
   `deploy/` directory in `/srv/docmate/releases/<sha>/`).
8. Point DNS at the new IP (keep TTL at 300 s in production so this is quick);
   check TLS: `curl -sI https://$DOMAIN/ | head -1`.
9. Enable backup timers, run `backup.sh full`, check alerts are flowing.

## 4. Deploys

**Normal deploy.** Merge to main → CI → Release (signed images) → Deploy
waits for approval in GitHub (Environments → production). Approve outside the
OPD peak (avoid 08:00-14:00 IST). Watch the job log, or on the server:
`tail -f /srv/docmate/logs/deploy/*.log`.

What `deploy.sh` does is listed in DEPLOYMENT section 6. Success ends with
`deployed <sha>`; `ssh <prod> sudo -u deploy cat /srv/docmate/state/current_sha`.

**Automatic rollback.** Any failure after the migration step redeploys the
previous release's images (schema is not downgraded). The job still fails, so
you will see it. Find the cause in the deploy log before retrying.

**Manual rollback.**

- GitHub: run Deploy manually with `action: rollback` (any SHA), or with
  `action: deploy` and an older released SHA.
- On the server: `sudo -u deploy /srv/docmate/releases/<previous-sha>/deploy.sh <previous-sha> --no-rollback`.
  `cat /srv/docmate/state/history` lists past releases.

**Migration rules.**

- Expand/contract only: a release may add tables, nullable columns, indexes
  (`CREATE INDEX CONCURRENTLY` in its own migration) and new code paths; it
  must keep working with the previous release's code. Drops, renames and
  `NOT NULL` on existing columns happen in a later release, after the code
  that needed the old shape is gone.
- A destructive migration needs a second reviewer and a fresh full backup
  (`$B/backup.sh full 1`) taken just before the deploy.
- If a migration fails half-way, Alembic's transaction rolls it back; the
  previous release keeps running. Fix forward.

**First deploy with the egress proxy** (the release that adds `egress-proxy`
and the `app` and `proxy` networks). Deploy it in the maintenance window: the
infrastructure step recreates Caddy on the new `app` network (a few seconds
without the edge). Caddy keeps its `edge` address, so the old api containers
still trust it until the rollout replaces them. Before the release, commit the S3 host to
`deploy/egress-proxy/allowlist.txt` if the provider is not AWS `ap-south-1`
(the server runs the file shipped with the release).
`deploy.env` needs no change (`CADDY_APP_IP` defaults to `172.30.6.10`).
Rolling back to an older release works with the same `deploy.env`.

**Infrastructure image bumps** (Caddy, Postgres): update `CADDY_IMAGE_TAG` /
`POSTGRES_IMAGE_TAG` in `deploy.env` in the maintenance window, then
`dc up -d caddy` / `dc up -d postgres`. A Postgres restart drops connections
for about 10-30 s; the API returns 503 meanwhile.

## 5. Backups and restore

### What exists

| Data | Mechanism | Where | Retention |
|---|---|---|---|
| Database | pgBackRest full (Sun 01:30) + diff (Mon-Sat 01:30) | repo1: `/srv/docmate/data/pgbackrest` (encrypted volume, AES-256 repo encryption) | 2 full cycles |
| Database | same schedule | repo2: offsite S3 bucket, other region/provider, AES-256 | 5 full cycles |
| Database WAL | continuous `archive_command` (async, 60 s `archive_timeout`) | both repos | covers the backups above (point-in-time recovery) |
| Documents | provider bucket with versioning | documents bucket | per hospital policy |
| Documents | nightly `rclone sync` (02:30) with deleted/overwritten objects kept under `deleted/<date>/` | offsite bucket | lifecycle rule on that bucket |
| Telemetry | OpenObserve on S3 | telemetry bucket | 400 days |
| Secrets | sops files in git + offline recovery key | git, sealed envelope | forever |

RPO: about 1 minute for the database (WAL), 24 hours for the offsite object
copy (the primary bucket is versioned). RTO target: 2 hours on existing
hardware, 4 hours onto a new VPS. Record the measured restore time from the
monthly drill report (`docmate_restore_drill_duration_seconds`).

### Checking

```bash
$B/backup.sh info          # every backup per repo, WAL range, status
$B/backup.sh check         # forces a WAL switch and checks it reached both repos
$B/backup.sh verify        # verifies repository checksums (weekly timer)
systemctl list-timers 'docmate-*'
journalctl -u 'docmate-backup@*' --since today
ls /srv/docmate/logs/restore-drill/   # monthly drill reports (audit evidence)
```

### Restore drill (automatic, monthly; manual, quarterly)

`docmate-restore-drill.timer` runs `$B/restore-drill.sh --repo 2` on the first
Sunday of each month: it restores the offsite backup plus WAL into a scratch
container (archiving off, no TCP listener), checks pgvector is present and
compares row counts per table with production, and writes a report. Quarterly,
run it by hand with `--repo 1` and with `--target '<timestamp>'`, and read the
report with the service owner.

### Point-in-time recovery (PITR) on the same server

Use when data was damaged (bad migration, mistaken bulk update) and you know
roughly when.

1. Find the target time (UTC) just before the damage, from the audit log or
   application logs in OpenObserve. Prefer a time a few seconds early.
2. Rehearse first: `$B/restore-drill.sh --repo 1 --target '2027-01-10 04:31:00+00'`
   and inspect the restored copy if needed (the script removes it on exit; to
   keep it, run the steps by hand). Decide with the service owner whether to
   roll the whole database back (loses everything after the target) or to copy
   selected rows from a restored copy.
3. Full rollback:
   ```bash
   dc stop api worker web            # stop writers; Caddy serves 502 meanwhile
   $B/backup.sh full 1               # keep the damaged state too (evidence, partial recovery)
   dc stop postgres
   dc run --rm --no-deps --entrypoint pgbackrest postgres \
     --stanza=docmate --repo=1 --delta \
     --type=time --target='2027-01-10 04:31:00+00' --target-action=promote restore
   dc up -d postgres && dc logs -f postgres    # wait for "database system is ready"
   dc up -d api worker web
   $B/backup.sh full                 # new timeline: take a fresh full to both repos
   ```
   `--delta` reuses unchanged files, so it is quick. If repo1 is damaged, use
   `--repo=2`.
4. Record in the incident register: target time, data lost window, who decided.

### Restore onto a new server (disaster recovery)

1. Provision (section 3, steps 1-5). Decrypt secrets:
   `sudo -u deploy deploy/scripts/decrypt-secrets.sh`.
2. Unpack `deploy/` of the last good release into `/srv/docmate/releases/<sha>`
   and `ln -sfn` it to `/srv/docmate/current`.
3. Restore the latest backup from the offsite repo:
   `dc run --rm --no-deps --entrypoint pgbackrest postgres --stanza=docmate --repo=2 restore`
   (add `--type=time --target=...` if needed).
4. `dc up -d postgres`, wait for promotion, then run the Deploy workflow for
   that SHA. Then `$B/backup.sh full`: repo1 on the new server starts empty.
5. Documents: if the primary bucket is lost, point `S3_*` in `app.enc.env` at
   a new bucket and copy back with rclone from `dst:<offsite>/current`.

### Object store restore

- One object overwritten or deleted: restore the previous version with the
  provider's console or `aws s3api list-object-versions` / `copy-object`.
- Bulk: `rclone copy dst:<offsite>/current src:<bucket>` (and
  `dst:<offsite>/deleted/<date>/` for objects deleted on that night).

## 6. Monitoring and alerts

- **OpenObserve** (tailnet): logs of every container, Caddy access logs
  (query strings and credentials stripped), host auth and audit logs; metrics
  from node-exporter, cAdvisor, postgres-exporter, Caddy and the job queue;
  traces from the API and worker. 30 days hot, 400 days on S3.
- **Traces** (`app/core/telemetry.py`): on when `OTEL_EXPORTER_OTLP_ENDPOINT`
  is set (compose sets it). FastAPI server spans are named by route template,
  with SQLAlchemy statement spans (no bound values) and httpx calls to the LLM
  and Sarvam APIs beneath them; the worker opens one
  `procrastinate.job <task>` span per job. Spans carry no query strings,
  headers, bodies or exception messages. Every API and worker log line inside
  a span has `trace_id` and `span_id`: search the logs by `trace_id` to read
  one request end to end.
- **Alerts**: `deploy/observability/alerts.json`, applied with
  `apply-alerts.sh`. Critical alerts go to `ALERT_DESTINATION`, warnings to
  `ALERT_DESTINATION_WARNING`.
- **External**: Uptime Kuma on the ops VPS checks `/api/health/ready`, the web
  front end, DNS and certificate expiry (21/14/7 days), and that OpenObserve
  is reachable (if it is not, in-stack alerting is blind).
- **Errors**: GlitchTip; triage new issues daily, assign or resolve.

| Alert | First checks |
|---|---|
| api-5xx-rate | GlitchTip newest issues; `dc logs --since 15m api`; `/api/health/ready` body; Postgres and ClamAV up? |
| queue-backlog / queue-oldest-job-age | `dc ps worker`; `dc logs --since 30m worker`; LLM provider status; raise `WORKER_CONCURRENCY` if CPU allows |
| queue-failures | worker logs for the failing task; OCR (Tesseract) or LLM errors; storage reachability |
| disk-space-low | `df -h`; `du -sh /srv/docmate/data/*`; WAL piling up (`wal-archive-*` alerts); `docker system df` |
| backup-stale-*, pgbackrest-status | `journalctl -u docmate-backup@diff`; `$B/backup.sh info`; S3 credentials or bucket reachability for repo2 |
| wal-archive-failing / -lag | `dc logs postgres | grep archive`; `/srv/docmate/data/logs/pgbackrest/`; `$B/backup.sh check` |
| objects-sync-stale | `journalctl -u docmate-objects-sync` |
| restore-drill-* | latest report in `/srv/docmate/logs/restore-drill/` |
| ntp-offset / ntp-unsynced | `chronyc tracking`; `chronyc sources -v`; outbound UDP 123 allowed by the provider? |
| host-reboot-required | schedule a reboot in the next maintenance window |
| container-oom | `dc ps`; which service; raise its limit or find the leak |
| memory-low | `docker stats --no-stream` |

## 7. Routine maintenance

**Maintenance window:** Sunday 22:00-23:59 IST (after the weekly full backup
of the previous night has been verified, before the next one).

- **Daily (5 min):** alerts overnight, GlitchTip new issues, failed jobs.
- **Weekly:** CrowdSec decisions (`dc exec crowdsec cscli decisions list`,
  `cscli alerts list`); disk growth trend; verify timer result.
- **Monthly:** patch window: `sudo apt-get update && sudo apt-get upgrade`
  (including Docker and Tailscale, held back from automatic upgrades), reboot
  if needed (unlock LUKS if manual); rebuild images (merge dependency updates);
  review the restore drill report; access review of admin UIs.
- **Quarterly:** secret rotation (below); manual DR exercise (restore onto a
  scratch VPS from repo2 and time it); capacity review; review this runbook.
- **Annually:** VAPT by a CERT-In-empanelled auditor; policy review; DPA
  renewals with every processor (VPS, object storage, LLM, SMTP); check the
  provider's MeitY empanelment covers the services used.

**Secret rotation.**

| Secret | How |
|---|---|
| `JWT_SECRET` | change in `app.enc.env`, deploy; all users must sign in again |
| App / monitor DB passwords | `dc exec -u postgres postgres psql -c "ALTER ROLE docmate PASSWORD '...'"` (and `pg_exporter`), update `app`, `postgres`, `exporter`, `otel` files, deploy |
| S3 keys | create the new key at the provider, update the file, deploy, delete the old key |
| CrowdSec bouncer keys | update `crowdsec`/`caddy` files and `/etc/crowdsec/bouncers/crowdsec-firewall-bouncer.yaml`, `dc up -d crowdsec caddy`, restart the host bouncer |
| pgBackRest cipher pass | cannot be changed for an existing repo: create a new repo path with the new pass, run a full backup into it, retire the old one after its retention |
| age server key | new key, `sops updatekeys`, deploy, delete the old key |
| CI deploy SSH key | new key pair; update `authorized_keys` on the server and `DEPLOY_SSH_KEY` in GitHub |

**CrowdSec false positive** (for example a hospital's NAT IP blocked):
`dc exec crowdsec cscli decisions delete --ip <ip>`; allow-list hospital
egress IPs permanently with a `crowdsecurity/whitelists`-style parser file in
`/srv/docmate/data/crowdsec/config/parsers/s02-enrich/`.

## 8. Incident response (security and personal data breaches)

Applies to any suspected unauthorised access, data leak, ransomware, account
compromise, defacement, or attack on servers, databases or applications.

**Clocks start when the incident is noticed.** Record that time as
`detected_at` in **Admin, Incidents** at once: the screen computes every
deadline below and keeps the incident on the *Notifications due* list until
each report is recorded. If the application itself is down, keep the record
on paper and enter it afterwards with the original time.

| Deadline | Obligation |
|---|---|
| T + 0 | Open an incident record (time noticed, who, what, CERT-In category). Call the service owner and the DPO / grievance officer. |
| **T + 6 h** | **Report to CERT-In** (CERT-In Directions of 28 April 2022 under section 70B(6) of the IT Act, direction (ii)) for incidents of the types in Annexure I of the Directions, using CERT-In's incident reporting form. Report what is known; follow up later. Record the time and CERT-In's reference in the incident. Also inform the hospital and the state health department as the contract requires. |
| Without delay | **DPDP** (personal-data breach only): give the Data Protection Board an initial intimation (nature, extent, timing, location, likely impact) and inform each affected data principal (what happened, likely consequences, what is being done, what they can do, contact). |
| **T + 72 h** | **DPDP:** detailed report to the Data Protection Board (updated facts, circumstances and reasons, mitigation, findings about who caused it, remedial measures, the notices sent to data principals). Section 8(6) of the DPDP Act and Rule 7 of the DPDP Rules 2025, in force from 13 May 2027; follow it now as practice. The Board can extend this on written request. |

**Contacts** (checked on 22 December 2026 through secondary sources; the
official sites were not reachable from the build environment, so confirm on
cert-in.org.in and dpbi.gov.in when filling section 1):

| Body | How to report | Status |
|---|---|---|
| CERT-In incident response | e-mail **incident@cert-in.org.in**; phone **1800-11-4949** (toll-free); fax 1800-11-6969 (an older form gives +91-11-24368546); reporting form and current details at https://www.cert-in.org.in | E-mail and phone agree across sources; fax unconfirmed |
| Data Protection Board of India | https://www.dpbi.gov.in (intimation and report as the Board prescribes) | Address confirmed; check whether online intimation is open |
| Hospital DPO / grievance officer | as configured in `GRIEVANCE_OFFICER_*` and section 1 | hospital to fill |

See [COMPLIANCE.md](COMPLIANCE.md) for the sources behind these deadlines.

Who is the data fiduciary (the hospital/state, or Doc-mate) decides who files
the DPDP notices; Doc-mate as a processor must inform the fiduciary
immediately. Settle this in the contract before go-live.

Steps:

1. **Triage.** Is patient data involved? Is the attacker still active? Assign
   an incident lead and a scribe. Severity: SEV1 = patient data exposed or
   system compromised; SEV2 = attempted, contained; SEV3 = suspicious.
2. **Preserve evidence** before changing anything: provider snapshot of the
   data and root volumes; export the relevant OpenObserve streams for the
   period (logs are kept 400 days, beyond CERT-In's 180); copy
   `/var/log/audit/`, `/var/log/auth.log`, `/srv/docmate/logs/`,
   `dc logs --timestamps > /root/incident-<date>-containers.log`;
   `docker ps -a`, `docker inspect` of affected containers. Hash the exports
   (`sha256sum`) and record them.
3. **Contain.** Block attacker IPs (`dc exec crowdsec cscli decisions add --ip <ip> --duration 720h`);
   revoke sessions (rotate `JWT_SECRET`); rotate any exposed secrets (section 7);
   disable compromised accounts; if necessary stop public traffic
   (`dc stop caddy`) while keeping admin access via Tailscale.
4. **Notify** as in the table above. Keep copies of everything sent, and
   record each report (time, reference) on the incident so it leaves the
   *Notifications due* list.
5. **Eradicate and recover.** Rebuild from known-good images (redeploy a
   signed SHA); if the host is suspect, provision a new VPS and restore
   (section 5); restore data with PITR if it was altered.
6. **Review** within 10 working days: timeline, root cause, what detection
   missed, actions with owners. File it in the incident register.

## 9. Operational playbooks

- **API down / 502 from Caddy.** `dc ps`; `dc logs --since 10m api`; check
  `/api/health/ready` from the host:
  `curl -s --resolve $DOMAIN:443:127.0.0.1 https://$DOMAIN/api/health/ready`.
  If a deploy just happened, roll back (section 4).
- **Database down.** `dc logs postgres`; disk full? (`df -h /srv/docmate`).
  Start it with `dc up -d postgres`. Corruption: PITR (section 5).
- **Disk full.** Free space quickly: `docker image prune -a --filter until=168h`,
  `journalctl --vacuum-time=30d`, old deploy logs. If `pg_wal` is large,
  archiving is failing: fix repo access, then `$B/backup.sh check`. Never
  delete files from `pg_wal` by hand. Grow the volume at the provider, then
  `sudo cryptsetup resize docmate-data && sudo resize2fs /dev/mapper/docmate-data`.
- **Worker backlog.** Check the worker is running and not OOM-killed; raise
  `WORKER_CONCURRENCY` (CPU bound by OCR) and redeploy; if the LLM provider is
  the bottleneck, jobs wait in the queue and are not lost.
- **LLM provider outage.** Jobs that call it fail and retry; clinical work
  without AI summaries continues. If prolonged, switch to the fallback
  provider in `app.enc.env` (see [LLM.md](LLM.md)) and deploy; never switch to
  a provider without an in-India DPA.
- **Object storage unavailable.** Uploads and document views fail;
  `/api/health/ready` reports it. Check the provider status page and keys.
- **Outbound call refused by the egress proxy.** The api and worker reach the
  internet only through `egress-proxy` (Squid). A host not in
  `deploy/egress-proxy/allowlist.txt` gets `TCP_DENIED/403`:
  `dc logs --since 10m egress-proxy | grep DENIED`. Changing the object-storage
  or LLM endpoint means adding its host there (it must also pass the
  residency guard, [LLM.md](LLM.md)), then deploy; the deploy runs
  `squid -k reconfigure`, which keeps open tunnels. Never add a wildcard for a
  whole cloud provider.
- **Certificate problem.** `dc logs caddy | grep -i acme`; port 80 must be
  reachable for HTTP-01; Caddy retries automatically. Certificates live in
  `/srv/docmate/data/caddy/data`.
- **Clock drift.** `chronyc tracking`; `chronyc sources`; if all NIC/NPL
  servers are unreachable, check outbound UDP 123 at the provider firewall.
- **ClamAV not ready after restart.** It loads signatures for 1-2 minutes;
  uploads fail closed until then.

## 10. Data lifecycle

Details and legal sources: [COMPLIANCE.md](COMPLIANCE.md).

- **Retention** is configured per class (`RETENTION_OPD_YEARS`,
  `RETENTION_DOCUMENT_YEARS`, `RETENTION_AUDIT_DAYS`, never under 365,
  `RETENTION_APP_LOG_DAYS`, never under 180). Operational logs: 400 days in
  OpenObserve. Backups: section 5.
- **Retention job.** `docmate.retention_purge` runs daily at 02:17 on the
  maintenance queue. Check it: **Admin, Retention** (dry-run preview) or
  `dc exec api python -m app.cli retention --dry-run`. It hard-purges
  restricted records past `retention_until` (files first; a failed file
  delete leaves the record for the next run), and archives and checkpoints
  audit rows past their period. Never delete audit rows by hand: the
  database refuses it, and the chain would no longer verify.
- **After any restore**, run `python -m app.cli retention` before reopening
  the service, so records purged since the backup are purged again.
- **Bucket lifecycle.** The documents bucket is versioned: a delete only adds
  a delete marker. Keep a lifecycle rule that expires non-current versions,
  within the backup retention. The offsite `deleted/<date>/` folders are
  purged by `objects-sync.sh` itself after `DELETED_RETENTION_DAYS`
  (default 35, in `backup.env`), so that side needs no provider lifecycle rule.
- **Erasure requests** are logged by reception and decided by the grievance
  officer in **Admin, Data requests**. The record is restricted at once and
  purged at the end of retention; a legal hold stops the purge.
- **Export**: access-request export (JSON or print) and FHIR export.
- **Decommissioning a hospital tenant:** export data for the hospital, delete its
  objects and rows, let backups expire (or delete the repos), destroy the LUKS
  key slot (`cryptsetup erase`) when the whole server is retired, and issue a
  signed certificate of deletion.

## 11. Compliance evidence pack

Keep these current in a shared, access-controlled folder:

- Architecture and data-flow diagram, including every processor and region.
- DPAs with VPS, object storage, LLM and SMTP providers; MeitY empanelment proof.
- VAPT reports and remediation evidence.
- Monthly restore drill reports and quarterly DR exercise records.
- Access reviews, joiner/leaver records, break-glass log.
- Patch records (`/var/log/apt/history.log`, image release history).
- NTP configuration (`/etc/chrony/chrony.conf`, `chronyc sources` output).
- Log retention proof (OpenObserve retention setting, oldest available log).
- Incident register (Admin, Incidents) and CERT-In / DPB correspondence.
- Data-request register (Admin, Data requests), audit checkpoints and
  archived audit ranges (`audit-archive/` in the documents bucket).
- Approved consent notice versions in each language, with the translator's sign-off.
