#!/usr/bin/env bash
# Makes a short-lived access token for the managed database's administrator, and writes one connection
# string for the one-off role step to a file in memory (/run/ledger-administrator, mode 0400). The
# machine's own service account asks the IAM Credentials API for a token for the administrator's
# service account, which Cloud SQL accepts as the password for that IAM user. The grant that allows it
# exists only while a person has switched the step on (K-24cd). The host, port and database come from
# the cell's db.conn, which holds no password. The token is on no command line and is printed nowhere.
# The file is never in the API's secret and is removed when the step ends.
set -euo pipefail

administrator="$1"
metadata=http://metadata.google.internal/computeMetadata/v1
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
# Cloud SQL names the administrator's IAM user by the service account's email without its suffix.
user=${administrator%.gserviceaccount.com}

for attempt in $(seq 1 24); do
  mine=$(curl -fsS -H 'Metadata-Flavor: Google' "$metadata/instance/service-accounts/default/token" | jq -r .access_token) || mine=
  if [ -n "$mine" ] && [ "$mine" != null ]; then
    # The token goes in a header read from standard input, not on the command line.
    answer=$(curl -fsS -X POST "https://iamcredentials.googleapis.com/v1/projects/-/serviceAccounts/$administrator:generateAccessToken" \
      -H @<(printf 'Authorization: Bearer %s\n' "$mine") \
      -H 'Content-Type: application/json' \
      -d '{"scope":["https://www.googleapis.com/auth/sqlservice.login"],"lifetime":"600s"}') && {
      password=$(jq -r .accessToken <<< "$answer")
      [ -n "$password" ] && [ "$password" != null ] || { echo "the administrator's token was not given" >&2; exit 1; }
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
    }
  fi
  echo "the administrator's token is not available yet (attempt $attempt)" >&2
  sleep 5
done
exit 1
