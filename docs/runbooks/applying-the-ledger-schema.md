# Applying the ledger schema to a deployed cell

Use this when an API machine stops with *"the cell's database has no ledger schema at this version: migrate it first"*. A cell's database is built empty. The API checks the schema at start and never changes it. `ledger-api migrate` puts the schema there, and a one-off unit on the API machine runs it from inside the network, where the database can be reached.

The step lets a service change a database schema, so keep it on only for the time it takes.

Every step below changes a real cloud account, so a person runs it, through its workflow. An agent never does.

## What it does

- Runs the same image as the API, with the one word `migrate`. It reads the connection in `db.conn` and nothing else: no listener, no tokens, no certificates.
- Applies each missing migration in order, each in its own transaction. A migration that fails leaves the schema at the last version that worked, and the unit stops.
- Is safe to run again. With nothing to apply it says so and changes nothing.
- Prints one line to the machine's console: `ledger-api: schema <name> is at version <n> (<a> applied, <b> already there)`. It never prints a host, a role or a password.
- Makes the API wait for it. If it fails, the API unit does not start.

With the setting off there is no such unit, and the machine is exactly as it was.

## Before you start

- The cell's database nodes are healthy: one steady container start each on the console.
- The API machine runs an image that has `ledger-api migrate`. If it does not, roll the image first: [Rolling a new API image](rolling-the-api-image.md), steps 1 to 5.
- A machine reads its boot configuration once, when it is made. The setting reaches a machine only when that machine is **replaced**.

## 1. Switch the setting on

Add the repository secret `TF_VAR_migrate_database` = `true` (see [How the inputs are given](exposing-the-api-in-aws.md#how-the-inputs-are-given)). Dispatch **`infra-apply`** with `env` = `uk`, `layer` = `api` and `action` = `plan`. Read the plan. It shows nothing replaced, because a machine ignores boot changes. That is expected.

## 2. Replace the machine

Replace one API machine as in [Rolling a new API image](rolling-the-api-image.md), step 7: plan with `replace` set to its address, read it, then apply and approve. That cell's API is down for a few minutes.

## 3. Check the result

Open "Get system log" for the machine in the cloud's console. Look for the line `ledger-api: schema ... is at version ...`. Then check the cell: `/healthz` says `status` `ok`.

If the unit failed, the log says `the migration failed, and the schema stays at its last good version`, and the API did not start. Nothing is half applied. Fix the cause. The unit tries again every 30 seconds by itself.

## 4. Switch the setting off

Delete `TF_VAR_migrate_database`. Plan the `api` layer, and read it. It shows no change to the machine, which keeps the unit until it is replaced. The unit does no more harm: it finds nothing to apply and ends. Remove it at the next replacement.

Do not leave the setting on. A machine that has it holds a role that can change the schema.

## Making a managed cell's application role

A managed database (RDS) has a private address only, so a hosted runner cannot reach it. A one-off unit on the API machine makes the role the API signs in as, from inside the network, before the schema step (K-24cc, K-24cd, K-24cda). It exists for all three clouds.

What it does: it reads the database's administrator secret with the machine's own role, into a file in memory that only the unit's container sees. It runs `ledger-api managed-role` (ten statements: a role with no password and no powers, tied to `rds_iam`, owning only the `ledger` schema). It removes the file whether it worked or not. It is safe to run again. It prints one line of counts, never a host, a role or a password.

What it costs: while the setting is on, the machine's role can read the administrator's secret. That is the only time it can. Turn it on for one apply and off again.

On Google Cloud the administrator has no password. The unit asks Google's IAM Credentials API for a ten-minute token for the administrator's service account, with the machine's own service account, and uses it as the password. While the setting is on, `roles/iam.serviceAccountTokenCreator` is given to the machine's service account on that one service account, and on no other. The unit finds the IAM user the infrastructure made (`database_user`) and limits it (eight statements), and makes nothing. In step 2 the plan shows that grant, the machine replaced and nothing else. In step 3 the log says `statements run: 8, failed: 0`. In step 4 the grant is removed. The IAM Credentials API must be on in the project. It has not been run on a real project, so the first run is the first proof.

On Azure the machine signs in as the administrator itself. A managed identity cannot make a token for another principal, so the `api` module makes the machine's identity an administrator of that one server while the setting is on (`azurerm_postgresql_flexible_server_active_directory_administrator`), and removes it when the setting is off. This is a wider grant than the other two clouds give: for that one apply, the machine can administer the server. The unit asks the machine's metadata service for a token and uses it as the password, under the machine's name. It reads the identity's object id from the token's own `oid` claim, checks its shape, and puts it in a file next to the connection file, which the command reads (`LEDGER_APPLICATION_OBJECT_ID_FILE`). Both files are in memory, mode 0400, mounted only into this unit's container, and removed with the directory. The unit makes the database principal for that object id with Entra's function (eight statements). In step 2 the plan shows the administrator and the machine replaced, and nothing else. In step 3 the log says `statements run: 8, failed: 0`. In step 4 the administrator is removed. It has not been run on a real server. Two things are unproven: whether Azure accepts a principal made for an object id that is also the administrator, and whether the administrator's name for a system-assigned identity is the machine's name. The first run is the first proof.

On a Lakebase cell the administrator is a Databricks service principal, apart from the API's (D-29, K-24bo). Its credentials are held in GitHub secrets, as any other service principal's are. The unit reads them from a cloud secret of its own, made by the `api` module only while the setting is on, and made empty. It is called `<machine name>/databricks-administrator` on AWS and `<machine name>-databricks-administrator` in the Azure vault. The value is a JSON object with two entries, `admin-oauth.json` (the same file as the [by-hand proof](proving-lakebase.md) uses, with the administrator's workspace, client id, endpoint and client secret) and `admin.conn` (one connection line with no password). These never pass through OpenTofu or its state. The `lakebase-administrator` workflow carries them from the `rotate-credentials` environment's GitHub secrets into that cloud secret (K-24bs, [credentialed workflows](../credentialed-workflows.md#8-carrying-a-lakebase-administrators-credentials-lakebase-administrator-k-24bs)). A person runs it before the machine is replaced. The unit writes both files to memory, and a third, `role.env`, which names the API principal's application id. It reads that from the `client_id` in the API's own sign-in file, so the principal made by the `lakebase-access` layer need not exist when the machine is made. It then runs `ledger-api managed-role` and prints `statements run: 10, failed: 0`. The files and the copy of the API's sign-in file are removed whether it worked or not. A Lakebase cell has no server to administer, so the machine is not made an administrator of anything. A project behind Private Link can be reached only from inside the network, and this unit runs there. It has not been run on a real project behind Private Link, so the first run is the first proof.

1. Before: `rotate-credentials` has run for this cell, so its `db.conn` has no password and its `db-sign-in` entry says `aws_iam` (K-24d, K-24e, K-24f). Switch the schema step on too ([above](#1-switch-the-setting-on)), so the order is role, then schema, then the API.
2. Add the repository secret `TF_VAR_create_database_role` = `true`. Plan the `api` layer with `replace` set to the AWS API machine, and read it. It shows the new policy `api-administrator-once` and the machine replaced, and nothing else.
3. Apply and approve. Open "Get system log" and look for `ledger-api: managed role: statements run: 10, failed: 0`.
4. Delete `TF_VAR_create_database_role`. Plan and apply the `api` layer again. The policy is removed at once, and the machine can no longer read the administrator's secret. The unit stays on the machine but is skipped on every later start, because it leaves a marker. It does no harm, and a replacement drops it.

If it fails, the log names the step (for example `the database refused a statement while limiting the role`), and the API does not start. Nothing is half made: each statement can be run again.

## If something goes wrong

| What you see | What it means |
| --- | --- |
| No `ledger-api: schema` line, and the API says "migrate it first" | The machine was not replaced after the setting was on. Do step 2. |
| `cannot connect to the cell's database` | The database nodes are not up, or the machine cannot reach them. Check the nodes first. |
| `the migration failed` | A migration hit an object that is already there, or a database error. The line after it names the cause. The schema stays at its last good version. |
| `the database is newer than this image` | The image is older than the schema. Roll a newer image. |

Keep logs out of public places, as everywhere else in these runbooks.
