# infra — local development services

`infra/docker-compose.yml` runs the backing services the backend needs on your
machine. The API and the web app run natively (hot reload); see
[`../docs/DEVELOPMENT.md`](../docs/DEVELOPMENT.md). The quickest start is
`make dev` (Linux/macOS) or `.\dev.ps1` (Windows), which use this file.

These are development defaults only. Production runs a different, hardened
stack: [`../deploy/compose.prod.yml`](../deploy/compose.prod.yml).

## Services

| Service    | Image                                   | What it is                                     | Host port |
|------------|-----------------------------------------|------------------------------------------------|-----------|
| `postgres` | `pgvector/pgvector:1.0.0-pg17-trixie`   | Postgres 17 + pgvector (same family as prod)   | `127.0.0.1:5432` |
| `s3`       | `chrislusf/seaweedfs:4.59` (`weed mini`) | S3-compatible object storage for uploads       | `127.0.0.1:9000` |
| `clamav`   | `clamav/clamav:1.5.5-debian13-slim`     | Virus scanner, optional (`--profile scan`)     | `127.0.0.1:3310` |

All images are pinned by digest. Ports bind to loopback only.

MinIO was replaced by SeaweedFS: the MinIO community edition lost its admin
console in early 2025, stopped publishing Docker images and binaries in
October 2025 and went into maintenance mode in December 2025. SeaweedFS is
Apache-2.0 and its single-process `mini` mode creates the bucket and access key
from environment variables on first start, so no init container is needed.
The S3 API stays on port 9000 and the dev keys keep their old values, so
existing `backend/.env` files keep working.

## Credentials (local dev only)

| Service  | User / key   | Password / secret | Database / bucket |
|----------|--------------|-------------------|-------------------|
| Postgres | `docmate`    | `docmate`         | `docmate`         |
| S3       | `minioadmin` | `minioadmin`      | bucket `docmate`  |

```
DATABASE_URL=postgresql+psycopg://docmate:docmate@localhost:5432/docmate
S3_ENDPOINT=http://localhost:9000
```

To scan uploads locally, start ClamAV and set `CLAMAV_HOST=localhost`,
`CLAMAV_PORT=3310` in `backend/.env`; otherwise leave `UPLOAD_SCAN=off`.

## Start / stop

```bash
docker compose -f infra/docker-compose.yml up -d                  # start
docker compose -f infra/docker-compose.yml --profile scan up -d   # start with ClamAV
docker compose -f infra/docker-compose.yml ps                     # status
docker compose -f infra/docker-compose.yml logs -f s3             # logs
docker compose -f infra/docker-compose.yml down                   # stop, keep data
docker compose -f infra/docker-compose.yml down -v                # stop, DELETE data
```

## Upgrading from the Postgres 16 setup

The database volume is now `docmate_postgres17-data`; a Postgres 16 data
directory cannot be opened by 17. The old `docmate_postgres-data` and
`docmate_minio-data` volumes are left untouched. Re-seed with `make dev-seed`
(or `.\dev.ps1 -Seed`), then remove the old volumes when you no longer need
them: `docker volume rm docmate_postgres-data docmate_minio-data`.

## Verify

```bash
docker exec -it docmate-postgres psql -U docmate -d docmate \
  -c "SELECT extname, extversion FROM pg_extension WHERE extname = 'vector';"

# Bucket exists (any S3 client; with the AWS CLI:)
AWS_ACCESS_KEY_ID=minioadmin AWS_SECRET_ACCESS_KEY=minioadmin \
  aws --endpoint-url http://localhost:9000 s3 ls
```

`postgres/init/01-extensions.sql` runs once on the first start of an empty data
directory and enables `vector`. Change it, then `down -v`, to re-run it.
