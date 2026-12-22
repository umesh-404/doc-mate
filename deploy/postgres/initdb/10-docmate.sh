#!/bin/bash
# Runs once, on first initialisation of an empty data directory.
# Creates the application and monitoring roles and the extensions.
# Passwords come from the container environment (postgres.env, decrypted
# from deploy/secrets/postgres.enc.env); they are passed to psql as variables
# so they never appear in a process list.
set -euo pipefail

: "${APP_DB_PASSWORD:?APP_DB_PASSWORD must be set}"
: "${MONITOR_DB_PASSWORD:?MONITOR_DB_PASSWORD must be set}"
APP_DB_NAME="${APP_DB_NAME:-docmate}"
APP_DB_USER="${APP_DB_USER:-docmate}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v app_db="$APP_DB_NAME" -v app_user="$APP_DB_USER" \
  -v app_pw="$APP_DB_PASSWORD" -v mon_pw="$MONITOR_DB_PASSWORD" <<'SQL'
CREATE ROLE :"app_user" LOGIN PASSWORD :'app_pw';
CREATE DATABASE :"app_db" OWNER :"app_user";
-- Read-only monitoring role for postgres-exporter and the OTel collector.
-- pg_monitor gives server statistics only; queue metadata columns are granted
-- per column by deploy/deploy.sh after migrations create the tables.
CREATE ROLE pg_exporter LOGIN PASSWORD :'mon_pw' CONNECTION LIMIT 5;
GRANT pg_monitor TO pg_exporter;
\connect :"app_db"
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
REVOKE ALL ON SCHEMA public FROM PUBLIC;
GRANT USAGE, CREATE ON SCHEMA public TO :"app_user";
GRANT USAGE ON SCHEMA public TO pg_exporter;
SQL
