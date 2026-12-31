#!/bin/bash
# Runs once, when the database volume is empty. The application gets its own account that is
# not a superuser, because superusers bypass row-level security.
set -euo pipefail
psql -v ON_ERROR_STOP=1 -v password="$SIGNET_DB_PASSWORD" --username "$POSTGRES_USER" <<'SQL'
CREATE ROLE signet_app LOGIN PASSWORD :'password' NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
CREATE DATABASE signet OWNER signet_app;
REVOKE ALL ON DATABASE signet FROM PUBLIC;
SQL
