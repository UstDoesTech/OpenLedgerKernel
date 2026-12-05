# Moving the proving environment to managed cells, and back

Use this when you want each cell's Postgres run by its cloud (an RDS Multi-AZ cluster, an Azure zone-redundant flexible server, a Cloud SQL regional instance) instead of by three machines running the node image. Use it the other way round to go back.

The steps are the same for every cloud. What differs is how far each cloud has got, and that is the first thing to read.

Every step below changes a real cloud account, so a person runs it, through its workflow. An agent never does. Use the proving environment only. It holds no real money and no customer data, and nothing here changes that.

## What is ready, and what is not

Two settings choose the kind. `cell_kind` sets it for all three cells. `cell_kinds` sets it for one cloud on its own, and wins over `cell_kind` for the cloud it names (K-24i). Today a managed cell can be made in every cloud, and in every cloud its API can be given the right to sign in and a role. But only AWS has a unit that makes the role from inside the network, so only AWS can be moved from start to finish:

| Piece | AWS | Azure | Google Cloud |
| --- | --- | --- | --- |
| The managed database | Yes | Yes | Yes |
| The API machine's right to sign in (K-24ba, K-24bb, K-24bc) | Yes | Yes | Yes |
| `rotate-credentials` writes a passwordless `db.conn` and the sign-in word (K-24d, K-24ce) | Yes | Yes | Yes |
| `rotate-credentials` fetches the database's public CA bundle (K-24f, K-24g, K-24gb) | Yes | Yes | Yes |
| The step that makes the application role, `ledger-api managed-role` and `ledger-pki managed-role` (K-24ca, K-24cb) | Yes | Yes | Yes |
| The one-off unit that runs that step from the API machine (K-24cc, K-24cd, K-24cda) | Yes | Not yet | Yes |

## What differs for Azure and Google Cloud

The steps below are for AWS. Azure and Google Cloud differ in these places, and nowhere else:

- **Azure.** Put `"azure":"managed"` in `cell_kinds`. The cloud has no grant to give: the machine's right to sign in is a database role, made in step 6 for the machine's managed identity. The identity's object id is `object_id` in the `api` layer's `database_principal` output, which you read from the layer's state, never from a log. Step 6 needs it (`LEDGER_APPLICATION_OBJECT_ID`, or `--object-id` for `ledger-pki managed-role`). The role is `ledger_app`, which is also what `db.conn` signs in as. The administrator has no password: its sign-in is an Entra access token, which a person makes for the run and is given as the password in the administrator's file. `rotate-credentials` fetches the roots Microsoft publishes and checks each against Microsoft's thumbprint, so it needs nothing from you.
- **Google Cloud.** Put `"gcp":"managed"` in `cell_kinds`. Step 4 makes the IAM database user and the machine's right to connect to that one instance. The credentials run needs one more step the first time: set the `api` layer's `rotation_identity_email` to the identities layer's `service_account` output and apply `api` again, so the run may read the instance's CA (K-24gb). Without it, `rotate-credentials` stops, before it writes anything, with a refusal from the Cloud SQL API, or with `a managed database in gcp has no public CA bundle this run can fetch yet` when the environment has no Google Cloud sign-in. The service signs in as the IAM user, `name@project.iam`, which is `database_user` in the `api` layer's `apis` output and which the credentials run writes into `db.conn`. Step 6 finds and limits that user and never makes it (`LEDGER_APPLICATION_ROLE`, or `--role`). The administrator's sign-in is an IAM access token, used as for Azure.
- **Only Azure has no unit for step 6 yet.** `create_database_role` makes the role from an AWS or a Google Cloud machine: on Google Cloud the machine's service account makes a short-lived token for the administrator, for one apply (see [Making a managed cell's application role](applying-the-ledger-schema.md#making-a-managed-cells-application-role)). Until K-24cda adds it, nothing runs the role step for an Azure cell from inside the network, because a managed database has a private address, so that cell's API cannot sign in.

So **move AWS alone**: set `cell_kinds` to `{"aws":"managed"}` and leave `cell_kind` at its default. **Do not set `cell_kind` to `managed` yet.** It makes three managed databases that cost money, one of which cannot be used until K-24cda. Google Cloud can be moved after AWS, with the extra apply above. Make an Azure cell managed only to look at it, and move it back. K-24cda brings the role step in for it, and then this page changes again.

## What you give up

- **No data is carried across.** Changing the kind destroys the old cells and makes new, empty ones. There is no copy. Everything in the old databases is gone: accounts, journals, entries, idempotency keys and the schema.
- **The control plane is not touched.** The `cells` layer does not write to etcd. Etcd keeps each account's home cell and epoch, its lease and every fence. After the move it still names a cell as the home of accounts that cell no longer holds. A new cell gets the fences back from etcd when it rejoins, but never the entries. In a proving environment that is acceptable: make the first entry again afterwards ([First entry](first-entry.md)). If you made accounts you want to keep, do not move.
- **The API machines are not replaced by the switch.** A machine reads its boot configuration once, when it is made. A machine that has to read a new setting is replaced afterwards, one at a time (step 6).

## What it costs

A managed database costs for as long as it exists, running or not.

- **AWS.** A Multi-AZ cluster is a writer and two standbys in three zones. `scripts/proving_power.sh pause --yes` stops the cluster, and AWS starts it again by itself after seven days.
- **Azure.** The flexible server has zone-redundant high availability, and **Azure cannot stop a server that has it**. Pausing for cost leaves it running. Only destroying it stops the cost.
- **Google Cloud.** `scripts/proving_power.sh pause --yes` stops the Cloud SQL instance. Its storage still costs.
- **All three.** Storage costs while paused. See [Pausing for cost](pausing-for-cost.md) for what keeps costing, and for the order to resume in.

A self-hosted cell is three machines, so a paused one costs its disks only. Moving to managed raises the bill for the time it exists. Move back when you have finished.

## Before you start

- You can approve the `infra-apply` and `rotate-credentials` environments, and you are working on `main`.
- Every cell is healthy now, and you have decided you can lose what is in it.
- The API machines run an image that has `ledger-api managed-role` and reads `LEDGER_DB_SIGN_IN_FILE`. If you are not sure, roll the image first: [Rolling a new API image](rolling-the-api-image.md).
- Nothing is paused. [Pausing for cost](pausing-for-cost.md) says how to resume.

## 1. Set the kind

Add the repository secret `TF_VAR_cell_kinds` = `{"aws":"managed"}` (see [How the inputs are given](exposing-the-api-in-aws.md#how-the-inputs-are-given)). It is not a secret, but the secrets are how `infra-apply` is given a setting. Leave `TF_VAR_cell_kind` out. A cloud that `cell_kinds` does not name stays as it is. Leave `TF_VAR_deletion_protection` out. It defaults to `true`, which is right while a managed cell holds data.

## 2. Plan the `cells` layer, and read it

Dispatch **`infra-apply`** with `env` = `uk`, `layer` = `cells` and `action` = `plan`. Read it. You should see:

- The AWS cell's three database machines and their data disks **destroyed**, and its managed database made. No Azure or Google Cloud machine, disk or database appears. The Azure cell's certificate secrets may show an in-place change to their tags (tags added, `file-encoding` removed). That is drift from earlier applies, it touches no value, and it is safe to apply.
- Nothing else. The `network`, `interconnect`, `private-access` and `api` layers are not in this plan, and an API machine and the load balancer are in the `api` layer. If the plan names anything outside the cells, stop.

The counts change as the modules do, so do not hold to a number. Hold to the shape: machines and disks destroyed, databases made, nothing outside the `cells` layer.

## 3. Apply the `cells` layer

Dispatch **`infra-apply`** again with `action` = `apply`, and approve. The cloud makes each database, which takes a while. Nothing else moves.

## 4. Plan and apply the `api` layer

The `api` layer reads the new cells' outputs. Dispatch **`infra-apply`** with `layer` = `api` and `action` = `plan`. Read it. On AWS you should see the policy that lets the API machine sign in to its database. On Google Cloud you should see the IAM database user and the right to connect to that one instance. On Azure you should see no change that grants a right. No machine is replaced in any cloud. A machine ignores a changed boot configuration, so a plan that replaces one is wrong. Do not apply it; see [Troubleshooting](troubleshooting.md). Then apply it.

## 5. Write the connection and the sign-in word

Dispatch **`rotate-credentials`** with `env` = `uk` and `kind` = `credentials`. Leave `proving` off: a managed cell's `db.conn` has no password, and the run never reads the managed database's administrator secret. Approve it. The run:

- fetches each managed cell's public CA bundle and puts it in the cell's secret as `db-ca.crt`;
- writes `db.conn` (a host, a port, the role `ledger_app` and no password; on Google Cloud the role is the IAM user, `name@project.iam`, that the api layer's `apis` output gives as `database_user`, because Cloud SQL lets the service sign in as no other name) and `db-sign-in` (the word the service signs in by) into the secret of each managed cell, whatever was there before.

Read its counts line. `database node certificates issued` is `0` for a managed cell, because no machine is its own. `database connections made` is the number of managed cells. `cells still missing a file` should be `0`.

## 6. Make the role and the schema, and replace the API machines

A new database has no application role and no schema. On AWS, follow [Making a managed cell's application role](applying-the-ledger-schema.md#making-a-managed-cells-application-role) and the schema steps above it, in that order: role, then schema, then the API. Both run as one-off units on the API machine, from inside the network, because a managed database has a private address. They need `TF_VAR_create_database_role` and `TF_VAR_migrate_database`, each switched on for one apply.

A machine reads its boot configuration once, so the new setting and the sign-in file reach it only when it is **replaced**. Replace each API machine once, one at a time, as in [Rolling a new API image](rolling-the-api-image.md), step 7, and check each before the next.

## 7. Check

- `/healthz` says `status` `ok` on every cell.
- The machine's console shows `ledger-api: managed role: statements run: 10, failed: 0` (eight on Azure and Google Cloud) and `ledger-api: schema ... is at version ...`. It shows no host, no role and no password.
- Run `scripts/first_entry_check.sh` ([First entry](first-entry.md)). It ends `steps: N, failed: 0`.
- Plan the `api` layer again and expect `0 to change`.
- Delete `TF_VAR_create_database_role` and `TF_VAR_migrate_database`, then plan and apply the `api` layer. The machine can no longer read the administrator's secret, and the service can no longer change the schema.

## Going back to self-hosted

This also destroys the managed database, with no data carried across.

1. Add `TF_VAR_deletion_protection` = `false`. Plan the `cells` layer and apply it. It changes the managed databases in place and destroys nothing. Without this the apply is refused, on purpose: an AWS cluster and a Cloud SQL instance refuse to be deleted while protection is on. Azure's server has no such setting, so it is destroyed without being asked.
2. Delete `TF_VAR_cell_kinds` (it goes back to `self_hosted`), and delete `TF_VAR_deletion_protection` once the cells have changed. Plan the `cells` layer and read it: the managed database **destroyed**, and the cell's three machines and data disks made. Apply it.
3. Plan and apply the `api` layer. Expect no machine replaced and the policy for signing in removed.
4. **Leave the old connection to the credentials run.** The managed cell's `db-sign-in` and passwordless `db.conn` are still in each cell's API secret. A credentials run removes both for a cell that is self-hosted (K-24h), and step 5 does it, so there is nothing to delete by hand. Left there, the service would try to sign in by token to a database that wants a password, and could not, so do not start the service before step 5. Leave `db-ca.crt`: the next step replaces it with the cell's own authority.
5. Run **`rotate-credentials`** with `kind` = `all` and `proving` off. Wait about five minutes for each database machine to start and write its administrator credential. The first run removes the old `db-sign-in` and `db.conn`. Run it again with `proving` on, which fills a new `db.conn`. This is the order in [Rotating certificates and credentials](rotating-credentials.md), "The first run, in order".
6. Replace the AWS API machine as in step 6, so that it stops reading the sign-in setting. Check as in step 7, and make the first entry again.

## If something goes wrong

Stop. A failed plan changes nothing, and so does a failed credentials run. Do not apply while a plan is failing.

| What you see | What it means |
| --- | --- |
| `a managed database in gcp has no public CA bundle this run can fetch yet`, or a refusal from the Cloud SQL API | A managed Google Cloud cell is in the environment (`cell_kind` set to `managed` does that). See [What differs for Azure and Google Cloud](#what-differs-for-azure-and-google-cloud). Nothing was written. |
| The `cells` plan wants to replace or destroy something in the `network` or `api` layers | It is not this layer's plan. Stop and read [Troubleshooting](troubleshooting.md). |
| The apply says the database cannot be deleted | Deletion protection is on, for AWS or Google Cloud. Do step 1 of "Going back". |
| The API does not start and the console says the schema is missing | Step 6 did not finish. The API checks the schema and never changes it. |
| The API does not start and the console names a sign-in step | `db-sign-in` is stale or missing, or the machine was not replaced after step 5. |
| Sign-in is refused after going back | `db-sign-in` is still in the secret. Do step 4 of "Going back". |

Keep logs out of public places, as everywhere else in these runbooks.
