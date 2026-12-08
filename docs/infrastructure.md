# Running the infrastructure

OpenTofu code in `infra/` builds the architecture across AWS, Azure and Google Cloud: private networks, encrypted links between them, a five-member etcd control plane (two, two and one members), and a database cell on each cloud. `infra/envs/README.md` lists every layer and the variables each one takes.

## Order

![Infrastructure layers and the guarded apply route](diagrams/infrastructure-and-apply.svg)

Each layer is its own OpenTofu root under `infra/envs/<env>/<layer>`, with state in an S3 bucket. Later layers read earlier ones through `terraform_remote_state`. Apply them in this order:

1. `network`
2. `private-access`
3. `interconnect`
4. `registries`
5. `control-plane`
6. `cell-first`
7. `workspace-aws`
8. `workspace-azure`
9. `lakebase-aws`
10. `lakebase-azure`
11. `cells`
12. `api`
13. `public-name`
14. `lakebase-access-aws`
15. `lakebase-access-azure`
16. `authority`
17. `identities`

Destroy in the reverse order. For a disposable environment the `infra-environment` workflow does it for you (`down`, see `credentialed-workflows.md`). The VPN gateways in `interconnect` and the private endpoints in `private-access` cost money whether or not anything runs, so only destroying those layers stops that cost.

## Applying a layer

You need credentials for the three clouds, an S3 bucket for state, and the images published (see below). From a layer's directory:

```
tofu init -backend-config="bucket=<state bucket>" -backend-config="key=<env>/<layer>" -backend-config="region=<region>"
tofu plan -out plan.tfplan
tofu apply plan.tfplan
```

The state path `<env>/<layer>` (no extension) is the one the `infra-apply` workflow uses, so state is the same whichever way you apply.

Secrets (the VPN pre-shared key, the administrator's SSH key) are passed as `TF_VAR_*` environment variables and never written to files. Read the plan before you apply it. Changing the kind of a cell replaces it.

## Images

The control plane runs etcd and the cells run the Postgres node image, each pulled from a private registry in its own cloud. `infra/images.json` records each image by digest. The Postgres entry holds a placeholder digest: publish the image from `images/postgres` with the `publish-postgres-image` workflow, then record the digest it prints.

## Before `cell-first`: the Entra group

The tenant's Azure PostgreSQL servers are administered by an Entra group that a person creates once:

```
az ad group create --display-name "<tenant> database administrators" --mail-nickname "<tenant>-db-admins"
az ad group show --group "<tenant> database administrators" --query id -o tsv
```

The second command prints the object id, which goes in `TF_VAR_azure_administrator_object_id` (the name goes in `TF_VAR_azure_administrator_name`). A group's id and name are not credentials.

## Keeping the bill down

Machine sizes in the layers are the module defaults. Pass smaller, burstable sizes for a proving environment (for example `t3.medium`, `Standard_B1ms` and `e2-medium`), which are not for production because their CPU is shared. Stopping machines saves compute but not disks, gateways or endpoints.

## Who applies

Applying changes real cloud accounts, so a person does it: from their own shell, or through the `infra-apply` workflow, which is guarded for a public repository and described in [`credentialed-workflows.md`](credentialed-workflows.md). The repository's other CI only formats, validates and lints (`.github/workflows/infra.yml`) and holds no cloud credentials.

## Cell kinds

A cloud's cell is `self_hosted`, `managed` or `lakebase`, set per cloud with `cell_kinds`, and any mixture works except Lakebase on Google Cloud. The cells layer makes self-hosted and managed cells. A Lakebase cell is made by the `workspace-<cloud>`, `lakebase-<cloud>` and `lakebase-access-<cloud>` layers, and the cells layer reads it from state. See `infra/envs/README.md` for how to choose and how to move a cloud between kinds.

### How a Lakebase cell's API signs in (K-24bd)

When a cell is Lakebase and its workspace and project exist, the `lakebase-access-<cloud>` layer makes a service principal and a client secret for it. It stores the secret in the cloud's secret manager (Secrets Manager on AWS, the platform Key Vault on Azure) as one entry, `db-oauth.json`: the workspace address, the client id and secret and the project's endpoint. Only the API machine's identity may read it. The machine reads it at boot and again on every refresh, beside the API secret, and the service signs in to the project with it (`LEDGER_DB_OAUTH_FILE`). The secret's name is decided by the api layer (`machines.<cloud>.databricks_secret_name`), so the machine can name it before the access layer exists. A cell that is not Lakebase has no such secret and its units are unchanged.

The client secret is in OpenTofu's state, which is the one exception to the rule that no secret is (decision D-28). It is never an output. If the account allows federation of the machine's own identity (`federation_allowed`), no client secret is made.

Order: apply `cells` and `api` (the machine starts and waits for the secret), then `lakebase-access-<cloud>`, then replace the machine or restart its service so it reads the secret. Not done yet: the service cannot sign in by federation without a client secret, and nothing writes the API secret's `db.conn` and `db-sign-in` entries for a Lakebase cell.

### The application role of a Lakebase cell (K-24bj)

`ledger-api managed-role` now also makes a Lakebase cell's application role, when the cell signs in as `lakebase_oauth`. The role is the service principal's application id, made by Databricks' own `databricks_create_role` function, which creates a role with LOGIN only. The step gives it the ledger's schema and nothing else: no superuser, no membership of `databricks_superuser` (a run takes it away if it finds it), no other schema. Run again, it changes nothing.

It signs in as the project's administrator with a short-lived token, from that administrator's own service principal file, `LEDGER_ADMIN_OAUTH_FILE`. The token stays in memory for the run. The step refuses to run if that file is the API's own `LEDGER_DB_OAUTH_FILE`, so the administrator's credential can never be what the API reads. `LEDGER_APPLICATION_ROLE` must be set to the application id. A person runs the step by hand: no boot unit runs it for Lakebase yet.

**Checked on a real project (2026-12-08).** A person ran the step against a throwaway Lakebase project with a public endpoint, from a developer's Linux machine, with an administrator service principal and the API's own, each with a client secret. The administrator could call the function. Two runs each sent 10 statements, and none failed. A check then showed the role can log in, is not a superuser, is not in `databricks_superuser` and owns the `ledger` schema. `ledger-api migrate` run as the API principal brought the schema to version 8, and a second run applied none. The run also found four gaps:

- A role that the project permission had already made, before any step ran and in the Databricks superuser group, was skipped by the step and then refused when the step limited it, because the administrator did not make it. Deleting that role by hand and running the step again made one that passed.
- A client secret made at the read level was refused, because the service always asks for the `all-apis` scope.
- A slow name lookup of about five seconds made every token call exceed its five second limit, so a good answer was reported as no answer.
- No boot unit makes the role from inside the network, which a project behind Private Link needs.

Waking after scale to zero was checked on the same project later that day. The check waited six minutes, one more than the five minute default, so the compute had scaled to zero. The API principal then signed in again and ran `ledger-api migrate`, which printed `schema ledger is at version 8 (0 applied, 8 already there)`. The wake time was not recorded.

Not yet checked: a connection ending while the API runs, a first entry through the API, signing in by federation, and a project behind Private Link.

### What a credentials run writes for a Lakebase cell (K-24bm)

For a cell whose manifest says `sign_in: lakebase_oauth`, `ledger-pki rotate-credentials` writes two entries into the cell's API secret: `db.conn` (the project's host and port, the service principal's application id as the user, and no password) and `db-sign-in` set to `lakebase_oauth`. The manifest's `role` must be that application id, a lower case UUID, and has no default. A run never reads or writes the Databricks secret, and never puts the client secret or `db-oauth.json` in the API secret.

### Signing in to Lakebase with no client secret (K-24bl)

When the API's sign-in file holds no `client_secret`, the service signs in by federation. The file names `identity` (`aws` or `azure`) and `audience`, which is the audience of the account's federation policy. The service asks its own cloud for an identity token for that audience (on Azure from the metadata service; on AWS from the regional token service, signed with the machine role's short-lived credentials, with the region from `LEDGER_DB_REGION`). It exchanges that token at the workspace for a Databricks token, then asks for the database credential as before. A file with a client secret works as before. No token or secret is logged or named in an error. Not yet applied: a person checks the exchange against a real account, and on AWS the account must have outbound identity federation turned on and the machine role must be allowed `sts:GetWebIdentityToken`.

