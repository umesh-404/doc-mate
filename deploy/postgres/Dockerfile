# syntax=docker/dockerfile:1
# Postgres 17 + pgvector 1.0.0 + pgBackRest 2.60.x for Doc-mate.
#
# Base: pgvector/pgvector:1.0.0-pg17-trixie (official pgvector image, Debian 13,
# built on the official postgres:17 image, which ships the PGDG apt source).
# pgBackRest comes from PGDG; the 2.60 series is pinned by wildcard so patch
# releases are picked up on rebuild. Bump the base tag and digest together.
FROM pgvector/pgvector:1.0.0-pg17-trixie@sha256:5b07d56d9dff59b4dcfa6bb385f1870c9c4a2f30389bab4444e8d361e0739061

# gosu is removed: the entrypoint uses it only when started as root, which this
# image never is (USER 999 below), and it carries Go stdlib CVEs
# (e.g. CVE-2025-68121).
# hadolint ignore=DL3008
RUN apt-get update \
    && apt-get install -y --no-install-recommends "pgbackrest=2.60*" ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && pgbackrest version \
    && install -d -o postgres -g postgres -m 0750 \
        /var/lib/pgbackrest /var/spool/pgbackrest /var/log/pgbackrest /tmp/pgbackrest \
    && rm -f /usr/local/bin/gosu

COPY --chmod=0644 postgresql.conf /etc/postgresql/postgresql.conf
COPY --chmod=0644 pgbackrest.conf /etc/pgbackrest/pgbackrest.conf
COPY --chmod=0755 initdb/ /docker-entrypoint-initdb.d/

# Run as postgres (uid 999) from the start: the entrypoint skips its chown/gosu
# step, so the container needs no capabilities. Host directories are created
# with this owner by deploy/host/provision.sh.
USER 999:999

CMD ["postgres", "-c", "config_file=/etc/postgresql/postgresql.conf"]
