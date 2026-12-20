#!/bin/sh
# Creates or updates the tables and sets the password of the limited login.
set -e
psql -v ON_ERROR_STOP=1 -q -f /db/schema.sql
psql -v ON_ERROR_STOP=1 -q <<'SQL'
\getenv office OFFICE_PASSWORD
alter role office password :'office';
SQL
echo "Tables are ready."
