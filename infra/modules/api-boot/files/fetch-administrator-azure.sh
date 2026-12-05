#!/usr/bin/env bash
# Makes a short-lived access token for the machine's own managed identity, which is the managed
# database's administrator for as long as a person has switched the one-off role step on (K-24cda), and
# writes one connection string for the step to a file in memory (/run/ledger-administrator, mode 0400).
# Azure Database for PostgreSQL takes a Microsoft Entra access token as the password. The user name is
# the identity's own name, which is the one argument. The host, port and database come from the cell's
# db.conn, which holds no password. The token is on no command line and is printed nowhere. The file is
# never in the API's secret and is removed when the step ends.
set -euo pipefail

user="$1"
imds=http://169.254.169.254
dir=/run/ledger-administrator

# The API image runs as an unprivileged user with every capability dropped, so a file that only root
# can read is refused ("Permission denied"). The directory and the file belong to that user, as the
# API's own secrets do, and nobody else can read them.
owner="${LEDGER_API_SECRETS_OWNER:-10001:10001}"
umask 077
mkdir -p "$dir"
chown "$owner" "$dir"
conn=$(cat /etc/ledger-api/secrets/db.conn)
field() { tr ' ' '\n' <<< "$conn" | sed -n "s/^$1=//p" | head -n 1; }
host=$(field host)
port=$(field port)
database=$(field dbname)
[ -n "$host" ] && [ -n "$port" ] && [ -n "$database" ] || { echo "db.conn does not name a host, a port and a database" >&2; exit 1; }

# The administrator's role is made by Azure a short while after the apply, so the sign-in is tried
# again for about two minutes.
for attempt in $(seq 1 24); do
  password=$(curl -fsS -H Metadata:true \
    "$imds/metadata/identity/oauth2/token?api-version=2018-02-01&resource=https%3A%2F%2Fossrdbms-aad.database.windows.net" \
    | jq -r .access_token) || password=
  if [ -n "$password" ] && [ "$password" != null ]; then
    # The identity's own object id is the token's `oid` claim. The role step makes the application
    # role for that object id and no other. It cannot be given in the machine's boot configuration,
    # because that configuration is made before the identity exists.
    claims=$(cut -d. -f2 <<< "$password" | tr '_-' '/+')
    while [ $(( ${#claims} % 4 )) -ne 0 ]; do claims="$claims="; done
    object_id=$(base64 -d <<< "$claims" 2>/dev/null | jq -r .oid) || object_id=
    [[ "$object_id" =~ ^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$ ]] || { echo "the token does not name the identity's object id" >&2; exit 1; }
    printf '%s\n' "$object_id" > "$dir/object-id"
    chmod 0400 "$dir/object-id"
    chown "$owner" "$dir/object-id"
    password=${password//\\/\\\\}
    password=${password//\'/\\\'}
    # A here-document, so nothing is printed and the token is on no command line.
    cat > "$dir/admin.conn.new" <<CONNECTION
host=$host port=$port user=$user password='$password' dbname=$database sslmode=require
CONNECTION
    chmod 0400 "$dir/admin.conn.new"
    chown "$owner" "$dir/admin.conn.new"
    mv "$dir/admin.conn.new" "$dir/admin.conn"
    exit 0
  fi
  echo "the administrator's token is not available yet (attempt $attempt)" >&2
  sleep 5
done
exit 1
