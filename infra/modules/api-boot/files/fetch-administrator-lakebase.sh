#!/usr/bin/env bash
# A Lakebase cell only. Reads the project administrator's cloud secret with the machine's own identity,
# and writes its two files for the one-off role step to /run/ledger-administrator, which is memory
# (K-24bo, D-29). The secret holds two entries: admin-oauth.json, the administrator's Databricks sign-in
# (workspace, client id, endpoint and client secret or federation), and admin.conn, one connection line
# with no password. These are the same two files a person makes by hand to prove a project.
# It reuses the cloud's own fetch script and the writer that checks every name first, so a missing entry
# stops the step. The files are never in the API's secret and are removed when the step ends.
set -euo pipefail

secret="$1"
dir=/run/ledger-administrator

# The API image runs as an unprivileged user with every capability dropped, so the directory belongs to
# that user, as the API's own secrets do, and nobody else can read it.
owner="${LEDGER_API_SECRETS_OWNER:-10001:10001}"
umask 077
mkdir -p "$dir"
chown "$owner" "$dir"

# The writer puts the entries in $dir and prints nothing. Nothing here quotes a value.
LEDGER_API_SECRETS_DIR="$dir" LEDGER_API_SECRETS_OWNER="$owner" \
  exec /opt/ledger-api/fetch-secrets.sh "$secret" admin-oauth.json admin.conn
