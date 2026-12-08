#!/usr/bin/env bash
# A Lakebase cell only. Reads the project administrator's cloud secret with the machine's own identity,
# and writes its two files for the one-off role step to /run/ledger-administrator, which is memory
# (K-24bo, D-29). The secret holds two entries: admin-oauth.json, the administrator's Databricks sign-in
# (workspace, client id, endpoint and client secret or federation), and admin.conn, one connection line
# with no password. These are the same two files a person makes by hand to prove a project.
# It also writes role.env, which names the role to make: the API service principal's application id, read
# from the client_id in the API's own sign-in file. That id is not known when the machine is made, because
# the principal is made by a layer that comes after it, so it is read here instead of being passed in.
# It reuses the cloud's own fetch script and the writer that checks every name, so a missing entry stops
# the step. Nothing here is in the API's secret, and all of it is removed when the step ends.
set -euo pipefail

administrator="$1"
api_sign_in="$2"
dir=/run/ledger-administrator
scratch=/run/ledger-administrator-api

# The API image runs as an unprivileged user with every capability dropped, so the directory belongs to
# that user, as the API's own secrets do, and nobody else can read it.
owner="${LEDGER_API_SECRETS_OWNER:-10001:10001}"
umask 077
mkdir -p "$dir" "$scratch"
chown "$owner" "$dir"
trap 'rm -rf "$scratch"' EXIT

# The writer puts the entries in the directory it is given and prints nothing. Nothing here quotes a value.
LEDGER_API_SECRETS_DIR="$dir" LEDGER_API_SECRETS_OWNER="$owner" \
  /opt/ledger-api/fetch-secrets.sh "$administrator" admin-oauth.json admin.conn
LEDGER_API_SECRETS_DIR="$scratch" LEDGER_API_SECRETS_OWNER="$owner" \
  /opt/ledger-api/fetch-secrets.sh "$api_sign_in" db-oauth.json

id=$(jq -r '.client_id // empty' "$scratch/db-oauth.json")
# A Lakebase role is named by an application id, a lower-case UUID. Anything else stops the step.
grep -Eq '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$' <<< "$id" || {
  echo "the API's sign-in file does not hold an application id" >&2
  exit 1
}
printf 'LEDGER_APPLICATION_ROLE=%s\n' "$id" > "$dir/role.env.new"
chmod 0400 "$dir/role.env.new"
mv "$dir/role.env.new" "$dir/role.env"
