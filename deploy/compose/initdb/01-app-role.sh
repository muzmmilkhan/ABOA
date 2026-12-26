#!/bin/sh
# Creates the application login role. It is a member of aboa_app (granted table privileges by
# migrations) and is NOT the table owner, so Row-Level Security applies to every query.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v app_password="$APP_DB_PASSWORD" <<'SQL'
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'aboa_app') THEN
    CREATE ROLE aboa_app NOLOGIN;
  END IF;
END $$;
SELECT format('CREATE ROLE aboa_api LOGIN PASSWORD %L IN ROLE aboa_app', :'app_password')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'aboa_api') \gexec
SQL
