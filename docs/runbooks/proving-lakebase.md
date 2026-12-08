# Proving a Lakebase cell on a real project, by hand

Use this when you want to see, on a real Databricks Lakebase project, that the kernel's Lakebase pieces work. The project's administrator makes the API's database role. The role is limited to the ledger's schema. The API signs in as that role and builds the schema.

A person did this once, on 2026-12-08, and this page is written from that run. It is the check that K-24bj waited on.

Use a throwaway project. It holds no real money and no customer data, and nothing here changes that. Every step changes a real Databricks workspace, so a person runs it. An agent never does. A project behind Private Link can be reached only from inside its network, so this page uses a project with its own public endpoint, and you delete it at the end. Nothing here touches a cloud environment.

## What you need

- A Databricks workspace you may make service principals and Lakebase projects in, with a public address your own machine can reach.
- The Databricks CLI, version 1.0 or later.
- Two service principals in that workspace: an **administrator** that makes and owns the project, and the **API's own**. Both must be members of the workspace. Make one secret for each with **all APIs** at the **Read and Write** level, or with no scope at all. A secret made at the read level is refused (see "What a failure looks like").
- The `ledger-api` binary, built with `cargo build --release -p api` on Linux. On Windows use WSL with an Ubuntu distribution, not Docker Desktop's own distribution. The first run installed `build-essential`, `pkg-config`, `libssl-dev`, `cmake`, `clang`, `protobuf-compiler` and `libprotobuf-dev` before the build passed. The build stops without the last two, on the etcd client's protobuf files.
- `psql`, `jq` and `curl`.
- For step 7, an etcd on loopback. `make up` starts one at `127.0.0.1:2379`, with three local Postgres nodes you will not use.

Keep every file below outside the repository and readable only by you. Never put one in an issue, a pull request or a log.

## The settings

Every setting is read by `ledger-api`. A file's path goes in the variable, and the secret goes in the file, never in the variable.

| Setting | Holds | Read by |
| --- | --- | --- |
| `LEDGER_DB_SIGN_IN` | `lakebase_oauth` | every command |
| `LEDGER_DB_FILE` | the API's connection string, with no password | `migrate` and the API |
| `LEDGER_DB_OAUTH_FILE` | the API principal's sign-in file | `migrate` and the API |
| `LEDGER_ADMIN_DB_FILE` | the administrator's connection string, with no password | `managed-role` only |
| `LEDGER_ADMIN_OAUTH_FILE` | the administrator's sign-in file | `managed-role` only |
| `LEDGER_APPLICATION_ROLE` | the API principal's application id | `managed-role` only |
| `LEDGER_SCHEMA` | the ledger's schema, `ledger` when unset | all three commands. Leave it unset |

The step refuses to run if the administrator's sign-in file is the API's own, so the administrator's credential can never be what the API reads.

A sign-in file is JSON with four entries:

```json
{
  "workspace": "<workspace address>",
  "client_id": "<application id of the principal>",
  "client_secret": "<secret of the principal>",
  "endpoint": "<the endpoint's resource name>"
}
```

A connection file is one line. The administrator's names the administrator's application id as the user, and the API's names the API principal's:

```
host=<endpoint host> port=5432 user=<application id> dbname=databricks_postgres
```

An application id is a lower case UUID, as the console shows it. A connection file that holds a password is refused, because with `lakebase_oauth` the service asks Databricks for a short-lived database credential for each connection.

## 1. Make the project as the administrator

Put a profile for the administrator in the CLI's config file, with the workspace address, the client id and the secret. Then make the project. Put the JSON in a file, because some shells (PowerShell and cmd) strip the double quotes from inline JSON, and the CLI then stops with "invalid character".

```sh
databricks postgres create-project <project name> --json @project.json --profile <profile>
databricks postgres list-branches projects/<project name> --profile <profile>
databricks postgres list-endpoints <branch resource name> --profile <profile>
```

`project.json` holds `{"spec": {"display_name": "<project name>"}}`. Note the endpoint's resource name (`projects/.../branches/.../endpoints/...`) and its host, which is `status.hosts.host` in the output. The default database is `databricks_postgres`.

## 2. Give the API principal permission on the project

In the workspace, give the API principal permission to connect to the project. This is a Databricks permission, not a Postgres one.

On the first run, the project's Roles page showed the API principal's role two minutes after this step, before any step of this page had made it, as a member of the Databricks superuser group. That the permission made it is a reading of the timing, and K-24bp checks it. If the role is there, step 4 stops. See "What a failure looks like".

## 3. Write the four files

Write the two sign-in files, one for each principal, with the same endpoint resource name, and the two connection files. Make them readable only by you.

## 4. Make the role

```sh
export LEDGER_DB_SIGN_IN=lakebase_oauth
export LEDGER_ADMIN_DB_FILE=<administrator's connection file>
export LEDGER_ADMIN_OAUTH_FILE=<administrator's sign-in file>
export LEDGER_DB_OAUTH_FILE=<API principal's sign-in file>
export LEDGER_APPLICATION_ROLE=<API principal's application id>
ledger-api managed-role
```

Run it twice. Each run must print the same line and exit with 0:

```
ledger-api: managed role: statements run: 10, failed: 0
```

The role is made by Databricks' own function, `databricks_create_role`, and is named by the application id. The step then limits it to login, grants it the ledger's schema, and takes away `databricks_superuser` if it finds it. It prints counts and the name of a step that failed, never a host, a role or a token.

## 5. Check the role

The role's own setting is not enough. Look at the database. Get a short-lived credential for the administrator and connect as the administrator:

```sh
databricks postgres generate-database-credential <endpoint resource name> --profile <profile> -o json
PGPASSWORD=<the token field> psql -v id=<API principal's application id> \
  "host=<endpoint host> port=5432 user=<administrator's application id> dbname=databricks_postgres sslmode=require"
```

Run these three queries:

```sql
select rolcanlogin, rolsuper, rolcreaterole, rolcreatedb from pg_roles where rolname = :'id';
select count(*) from pg_auth_members m
  join pg_roles g on g.oid = m.roleid join pg_roles u on u.oid = m.member
  where g.rolname = 'databricks_superuser' and u.rolname = :'id';
select pg_get_userbyid(nspowner) = :'id' from pg_namespace where nspname = 'ledger';
```

They must give `t, f, f, f`, then `0`, then `t`. The role can log in and is no superuser. It cannot make roles or databases, is not in `databricks_superuser`, and owns the `ledger` schema. A second run in step 4 changes nothing, because every statement is safe to repeat.

## 6. Migrate as the API principal

Switch to the API's own files and take the administrator's away:

```sh
export LEDGER_DB_SIGN_IN=lakebase_oauth
export LEDGER_DB_FILE=<API's connection file>
export LEDGER_DB_OAUTH_FILE=<API principal's sign-in file>
unset LEDGER_ADMIN_DB_FILE LEDGER_ADMIN_OAUTH_FILE LEDGER_APPLICATION_ROLE
ledger-api migrate
ledger-api migrate
```

The first run prints `ledger-api: schema ledger is at version 8 (8 applied, 0 already there)`, and the second `(0 applied, 8 already there)`. The version is the number of the latest migration, so it will grow. This proves the API principal signs in with its own token and builds the schema as its owner.

## 7. Make a first entry

Make a tokens file for a test tenant. A token has at least 32 characters, a tenant starts `ten_` and a principal starts `usr_`:

```json
[{"token": "<at least 32 characters>", "tenant": "ten_<name>", "principal": "usr_<name>"}]
```

Start the API on loopback with the same Lakebase settings as step 6, and run the smoke script from another terminal:

```sh
export LEDGER_NODE=<cell name, such as proving-01>
export LEDGER_TOKENS_FILE=<the tokens file>
export LEDGER_ETCD_ENDPOINTS=http://127.0.0.1:2379
ledger-api
```

```sh
LEDGER_API_URL=http://127.0.0.1:8080 LEDGER_API_TOKEN_FILE=<a file holding the token> scripts/smoke_write.sh
```

The API prints that it is listening, and `/healthz` says `"status":"ok"`. The script must end with `steps: 9, failed: 0`. A start with no schema stops with "the cell's database has no ledger schema at this version: migrate it first".

**Not yet run against Lakebase.** The same settings, with a local Postgres in place of the project, gave all nine steps `ok`. Nobody has run it against a Lakebase project.

## 8. End the connection, and see the API recover

With the API running and step 7 passing, end the connection from the project's side. Restart the compute from the project's page, or leave it idle until it scales to zero, which takes five minutes by default. The API sees the connection close, signs in again with a fresh token and carries on. Run the smoke script again. It must end with `steps: 9, failed: 0`, and the API must not have been restarted.

If the API cannot sign in again within its lease, it stops and says it "lost the connection to the cell's database and could not sign in again within the lease".

**Not yet run against Lakebase.** K-24bk proves the recovery with a simulated token source. Nobody has watched it on a real project. The Lakebase module for a real cell sets scale to zero off, so this check shows the same recovery by a different route. Waking after scale to zero is a different check. It was run on 2026-12-08 and passed, and `docs/infrastructure.md` records it.

## 9. Delete everything

- Delete the project. It is permanent: `databricks postgres delete-project projects/<project name> --profile <profile>`.
- Delete both secrets and both service principals.
- Delete the four files, the tokens file and the CLI profile, and unset the variables.

## What a failure looks like

| What it says | Why, and what to do |
| --- | --- |
| `the identity service did not answer` | Databricks was not reached in time. Each token call has a five second limit. A slow name lookup, such as five seconds in WSL, takes a good answer past it. Time the two calls with `curl`. If the name lookup is slow, fix the resolver. K-24br gives the calls a longer limit and a retry. |
| `the identity service refused this machine's identity` | Databricks answered with a refusal. Call the token endpoint with `curl` to see why. `access_denied` with "Scopes 'all-apis' are not assigned" means the secret was made at the read level. Make a new secret at Read and Write. K-24bq lets the file name a narrower scope. Otherwise check the principal's id and secret, and that it is a member of the workspace and has its project permission. |
| `the database refused a statement while making the role` | The administrator may not call the Databricks function. Stop, and tell whoever owns the design. This is the risk K-24bj was waiting on, and it did not happen on the first run. |
| `the database refused a statement while limiting the role` | The role exists and the administrator did not make it, so it may not alter it. This happened on the first run, when the project permission had made the role. Delete that role on the project's Roles page and run step 4 again. K-24bp makes the step cope with it. |
| `managed-role: LEDGER_ADMIN_OAUTH_FILE must not be the API's own LEDGER_DB_OAUTH_FILE` | Both variables name the same file. Use two files. |
| `managed-role: set LEDGER_APPLICATION_ROLE to the service principal's application id` | The variable is not set. |
| `a role, database or schema name is not allowed` | The application id is not a lower case UUID, or the schema name is not allowed. |
| `LEDGER_DB_FILE: holds a password` | A connection file holds a password. Take it out. |

A command exits with 2 for a settings or connection problem and with 1 for a failure after it started.

## What is still not proven

A real Lakebase cell in the UK environment needs more than this page shows. Each gap has a task:

| Not proven | Task |
| --- | --- |
| No boot unit makes the role from inside the network, which a project behind Private Link needs. Where the administrator's sign-in lives is an open decision, D-29. | K-24bo |
| A role that already exists and that the administrator did not make stops the step. | K-24bp |
| The sign-in always asks for the `all-apis` scope, so a narrower secret is refused. | K-24bq |
| Each token call has a five second limit and no retry. | K-24br |
| Steps 7 and 8 have not been run against a Lakebase project. | None yet. A person runs them. |
| Signing in by federation, with no client secret, has not been run on a real account. | K-24bl built it, and a person checks it. |
| A project behind Private Link, with its customer-managed key, has not been run. | I-01wi and I-01wj make the workspaces. |

See also [Applying the ledger schema](applying-the-ledger-schema.md), [First entry](first-entry.md) and [Lakebase fit](../lakebase-fit.md).
