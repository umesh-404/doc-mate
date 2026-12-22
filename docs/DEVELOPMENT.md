# Development: local quickstart

How to run the full Doc-mate stack on your machine: backing services in
Docker, the backend and frontend directly on the host for fast reloads.

For the architecture and product context, read [`PROJECT.md`](PROJECT.md)
first. Production is described in [`DEPLOYMENT.md`](DEPLOYMENT.md).

## Prerequisites

- **Docker** with Compose v2 (`docker compose`, not `docker-compose`)
- **Python 3.12** (the version the production images use)
- **Node.js 24** with npm
- Linux/macOS: bash and `make`. Windows: PowerShell.

## One command

```bash
make dev            # Linux / macOS  (same as scripts/dev.sh)
.\dev.ps1           # Windows
```

Both do the same thing:

1. Check Docker and refuse to start if another project's container already
   holds port 5432 or 9000 (they never stop other containers).
2. Start Postgres 17 + pgvector and the S3 store (`infra/docker-compose.yml`).
3. Wait for Postgres, run `alembic upgrade head`.
4. Seed demo data if the `patients` table is empty (`make dev-seed` /
   `.\dev.ps1 -Seed` forces it).
5. Write `frontend/.env.local` with `NEXT_PUBLIC_API_URL=http://localhost:8000`
   and install frontend packages if needed.
6. Run the API (`uvicorn --reload`, port 8000) and the web app
   (`npm run dev`, port 3000).

`scripts/dev.sh` also creates `backend/.venv` and `backend/.env` from
`.env.example` on first run. `dev.ps1` expects `backend\.venv` to exist (see
the manual steps below). Stop with `make stop` / `.\dev.ps1 -Stop`; Ctrl+C
stops the servers.

Other targets: `make infra`, `make migrate`, `make test`, `make lint`,
`make typecheck`, `make infra-reset` (deletes local data), `make help`.

## The stack, and what runs where

| Layer | How it runs | Port |
|---|---|---|
| Postgres 17 + pgvector | Docker (`infra/`) | `127.0.0.1:5432` |
| S3 store (SeaweedFS) | Docker (`infra/`) | `127.0.0.1:9000` |
| ClamAV (optional, `--profile scan`) | Docker (`infra/`) | `127.0.0.1:3310` |
| Backend (FastAPI) | host, `uvicorn` | `8000` |
| Frontend (Next.js) | host, `npm run dev` | `3000` |

MinIO was replaced by SeaweedFS because MinIO no longer publishes community
images; the S3 port (9000) and the dev keys are unchanged. Details in
[`../infra/README.md`](../infra/README.md).

> Upgrading from the old setup: the database moved from Postgres 16 to 17
> under a new volume (`docmate_postgres17-data`), so you start with an empty
> database and the launcher re-seeds it. The old volumes are not deleted; see
> `infra/README.md`.

## Manual steps (what the launcher automates)

```bash
docker compose -f infra/docker-compose.yml up -d

cd backend
python3.12 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env             # Windows: Copy-Item .env.example .env
alembic upgrade head
python -m scripts.seed && python -m scripts.seed_demo && python -m scripts.seed_cohort
uvicorn app.main:app --reload --port 8000
```

In a second terminal:

```bash
cd frontend
npm ci
cp .env.example .env.local       # needs NEXT_PUBLIC_API_URL=http://localhost:8000
npm run dev
```

The backend loads `backend/.env`. In development, uploads are not virus
scanned unless you start ClamAV (`--profile scan`) and set
`CLAMAV_HOST=localhost` and `CLAMAV_PORT=3310`; production refuses to start
without a scanner unless `UPLOAD_SCAN=off`.

## Handy URLs and credentials (local dev only)

| What | URL | Credentials |
|---|---|---|
| Frontend | <http://localhost:3000> | demo logins below |
| Backend API docs | <http://localhost:8000/docs> | disabled when `ENVIRONMENT=production` |
| S3 API | <http://localhost:9000> | `minioadmin` / `minioadmin`, bucket `docmate` |
| Postgres | `localhost:5432` | `docmate` / `docmate`, db `docmate` |

### Demo logins (seeded)

| Role | Username | Password |
|---|---|---|
| Reception | `reception@demo` | `demo1234` |
| Doctor | `doctor@demo` | `demo1234` |

## Checks before pushing

CI (`.github/workflows/ci.yml`) runs these; run them locally first:

```bash
make lint                                  # ruff + next lint
make test                                  # pytest
cd backend && alembic check                # models and migrations agree
cd frontend && npm run typecheck && npm run build
```

CI also runs pip-audit, npm audit, a gitleaks secret scan and Trivy. Never
commit real secrets: production secrets live only in
`deploy/secrets/*.enc.env`, encrypted with sops.

## Production-like run (optional)

To try the production images locally, build them and render the production
compose file:

```bash
docker build -t docmate-api --target api backend
docker build -t docmate-worker --target worker backend
docker build -t docmate-web frontend
make prod-config SECRETS_DIR=/path/to/dir/with/placeholder/env/files
```

## Troubleshooting

- **Port already in use (5432 / 9000 / 3000 / 8000).** Stop the other
  process, or change the host side of the port mapping in
  `infra/docker-compose.yml` and the matching URL in your `.env`.
- **Backend cannot connect to the database.** Check
  `docker compose -f infra/docker-compose.yml ps` and that `DATABASE_URL`
  points at `localhost:5432` with user, password and database `docmate`.
- **`type "vector" does not exist` on migrate.** The init script only runs on
  an empty data directory. Reset with `make infra-reset` and start again.
- **File upload / storage errors.** Check `docker logs docmate-s3` and that
  `S3_ENDPOINT=http://localhost:9000`. The `docmate` bucket is created on the
  first start of the S3 container.
- **Frontend calls fail / CORS.** `NEXT_PUBLIC_API_URL` must be
  `http://localhost:8000` and the backend's `CORS_ORIGINS` must include
  `http://localhost:3000`.
- **Docker not running.** Every `docker compose` command fails immediately;
  start Docker first.
