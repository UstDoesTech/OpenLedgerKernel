# Postgres node image

One image runs one node of a cell's Postgres, as primary or standby. It is vanilla
PostgreSQL 18 (Debian 13, so OpenSSL 3.5 and the hybrid post-quantum key exchange) from the official image, with no extensions, no logical replication slots and no
replication slots of any kind. A node agent (`crates/node-agent`) prepares the node and then
becomes `postgres`.

## What a node needs when it starts

| Mount | Holds |
| --- | --- |
| `/etc/ledger/node.json` | The node's configuration (below). |
| `/run/secrets/tls` | `server.crt`, `server.key`, `ca.crt`, and on a standby `replication.crt` and `replication.key`. |
| `/var/lib/postgresql/data` | The data volume. Encrypt it with the customer's key. |
| `/secrets/out` | A directory the primary writes the administrator's credential to, once. Mount the customer's secret store here. |
| `/run/ledger` | A small in-memory volume. |

The image can run with a read-only root file system, all capabilities dropped, no privilege
escalation, and no route to the internet.

## Configuration

```json
{
  "tenant": "ten_acme",
  "node": "cell-a-n1",
  "role": "primary",
  "postgres_version": 18,
  "primary_address": "cell-a-n1.db.internal",
  "synchronous_standby_names": "ANY 1 (cell-a-n2, cell-a-n3)",
  "secret_id": "cell-a/administrator"
}
```

`port` (default 5432), `primary_port` and `secret_store` are optional. A standby has an empty
`synchronous_standby_names`. Unknown fields are refused.

## Where the administrator's credential goes

`secret_store` says where the primary keeps the credential it makes on first start. After
writing it the primary reads it back, and only then sets it in the database.

| `secret_store` | `secret_id` is | Signs in with |
| --- | --- | --- |
| `{"kind": "file", "dir": "/secrets/out"}` (the default) | any name; it becomes the file name | nothing: a mounted directory |
| `{"kind": "aws_secrets_manager"}` | the secret's ARN, `arn:aws:secretsmanager:<region>:<account>:secret:<name>` | the machine's role |
| `{"kind": "azure_key_vault"}` | `https://<vault>.vault.azure.net/secrets/<name>` | the machine's managed identity |
| `{"kind": "gcp_secret_manager"}` | `projects/<project>/secrets/<name>` | the machine's service account |

The cloud stores take no key, token or address. The agent gets a short-lived token from the
machine's metadata service each time and reaches the store over HTTPS, so the machine needs a
private route to it (a private endpoint) and the right to write and read that one secret. A
reference in the wrong form stops the node before it makes a database. In the AWS case, run the
container so that it can reach the metadata service (a hop limit of 2, or host networking).

## The application role

When `api_secret` and `api_host` are set on a primary, its first start also makes the role the API
signs in as, and writes that role's connection string into the cell's API secret.

```json
{
  "api_secret": "cell-a/api",
  "api_host": "cell-a-db.internal",
  "api_port": 5432
}
```

`api_secret` is a reference in the same form as `secret_id`, for the same kind of store, and is not
the administrator's secret. `api_host` is the address the API uses to reach the cell's database,
which is not always the primary's own. `api_port` defaults to `port`. Set both or neither.

- Before it makes anything, the primary reads the API secret and writes the same text back. A node
  that cannot do that stops there, with nothing made.
- The role is `ledger_app`. It has a password the agent makes (256 random bits, in hexadecimal),
  and no power: no superuser, no making roles or databases, no group membership, no temporary
  tables. It owns one schema, `ledger`, and its search path is that schema.
- The password goes to the API secret's `db.conn` before the role exists, and is kept nowhere else.
  Every other entry of the secret is kept as it was. If a run wrote the secret at the same moment,
  the agent writes again, up to three times.
- It happens only on a node's first start. A cell whose primary has already started has no such
  role, and its `db.conn` stays as it was.

## How the nodes behave

- **Commits.** The primary returns a commit once any one standby has it, so losing one node
  loses nothing. With both standbys down, commits wait.
- **TLS.** TLS 1.3 only. A connection without TLS matches no access rule. Standbys prove who
  they are with a client certificate whose name is `replicator`. There is no replication
  password. The primary's certificate must name `primary_address`.
- **Administrator.** On its first start the primary makes a 256-bit password for the role
  `ledger_admin`, writes it to the secret store, and sets it. It is never logged.
- **Role checks.** A node refuses to start if its configuration disagrees with its data. A
  promoted standby is not quietly turned back into a follower.
- **Failover is manual.** Promote a standby on purpose, then change its configuration.
