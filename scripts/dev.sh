#!/usr/bin/env bash
# Doc-mate local dev launcher for Linux and macOS (Windows: .\dev.ps1).
#
#   scripts/dev.sh          start Postgres + S3, migrate, seed if empty, run API + web
#   scripts/dev.sh --seed   same, but always run the seeders
#   scripts/dev.sh --stop   stop the containers (data volumes are kept)
#
# API  -> http://localhost:8000  (docs at /docs)
# Web  -> http://localhost:3000  (reception@demo / doctor@demo, password demo1234)
# Ctrl+C stops both servers; the containers keep running.
set -Eeuo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
compose=(docker compose -f "$root/infra/docker-compose.yml")
backend="$root/backend"
frontend="$root/frontend"
py="$backend/.venv/bin/python"

step() { printf '\033[36m==>\033[0m %s\n' "$*"; }
fail() { printf '\033[31mxx \033[0m %s\n' "$*" >&2; exit 1; }

seed=0
case "${1:-}" in
  --stop) step "Stopping containers (volumes kept)"; "${compose[@]}" down; exit 0 ;;
  --seed) seed=1 ;;
  "") ;;
  *) fail "usage: $0 [--seed|--stop]" ;;
esac

# --- 1. containers -------------------------------------------------------------
step "Checking Docker"
docker info >/dev/null 2>&1 || fail "Docker is not responding. Start Docker and re-run."

# Refuse to start on top of another project's containers; never stop them.
while read -r name ports; do
  for port in 5432 9000; do
    if [[ "$ports" == *":$port->"* && "$name" != docmate-* ]]; then
      fail "Port $port is already used by container '$name'. Stop that project first."
    fi
  done
done < <(docker ps --format '{{.Names}} {{.Ports}}')

step "Starting Postgres + S3"
"${compose[@]}" up -d

step "Waiting for Postgres"
for _ in $(seq 1 30); do
  docker exec docmate-postgres pg_isready -U docmate -d docmate >/dev/null 2>&1 && break
  sleep 1
done
docker exec docmate-postgres pg_isready -U docmate -d docmate >/dev/null 2>&1 \
  || fail "Postgres did not become ready in 30s. Check: docker logs docmate-postgres"

# --- 2. backend ----------------------------------------------------------------
if [[ ! -x "$py" ]]; then
  step "Creating backend virtualenv"
  python3 -m venv "$backend/.venv"
  "$py" -m pip install --quiet --upgrade pip
  "$py" -m pip install --quiet -r "$backend/requirements.txt"
fi
[[ -f "$backend/.env" ]] || { step "Creating backend/.env from .env.example"; cp "$backend/.env.example" "$backend/.env"; }

step "Running migrations"
(cd "$backend" && "$py" -m alembic upgrade head)

count="$(docker exec docmate-postgres psql -U docmate -d docmate -tAc 'SELECT count(*) FROM patients' 2>/dev/null | tr -d '[:space:]' || true)"
if [[ $seed -eq 1 || "$count" == "0" ]]; then
  step "Seeding demo data"
  for s in scripts.seed scripts.seed_demo scripts.seed_cohort; do
    (cd "$backend" && "$py" -m "$s")
  done
else
  step "Database already has ${count:-?} patients, skipping seed (use --seed to force)"
fi

# --- 3. frontend ---------------------------------------------------------------
api_line="NEXT_PUBLIC_API_URL=http://localhost:8000"
if ! grep -qxF "$api_line" "$frontend/.env.local" 2>/dev/null; then
  step "Writing frontend/.env.local"
  printf '%s\n' "$api_line" > "$frontend/.env.local"
fi
if [[ ! -d "$frontend/node_modules" ]]; then
  step "Installing frontend packages"
  (cd "$frontend" && npm ci)
fi

# --- 4. servers ----------------------------------------------------------------
pids=()
cleanup() { kill "${pids[@]}" 2>/dev/null || true; wait 2>/dev/null || true; }
trap cleanup EXIT INT TERM

step "Starting API on :8000 and web on :3000 (Ctrl+C to stop)"
(cd "$backend" && exec "$py" -m uvicorn app.main:app --reload --port 8000) &
pids+=($!)
(cd "$frontend" && exec npm run dev) &
pids+=($!)

printf '\n  App   http://localhost:3000   (reception@demo / doctor@demo, password demo1234)\n'
printf '  API   http://localhost:8000/docs\n'
printf '  S3    http://localhost:9000   (SeaweedFS; keys minioadmin / minioadmin)\n\n'
wait -n "${pids[@]}"
