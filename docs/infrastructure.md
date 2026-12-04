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
13. `lakebase-access-aws`
14. `lakebase-access-azure`
15. `authority`
16. `identities`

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

### How a Lakebase cell's API signs in (K-24bd, in part)

The boot module gives the service `LEDGER_DB_OAUTH_FILE`, the secret's optional `db-oauth.json` entry: the Databricks workspace address, the service principal's client id and the project's endpoint. A cell that is not Lakebase has no such entry and is unchanged. The principal and its permission are made by the `lakebase-access-<cloud>` layers only for a Lakebase cell. When the account allows federation of the machine's own identity there is no client secret anywhere. When it does not, the client secret is kept in a secret of its own that only the machine may read (decision D-28), never as an output. Two parts are not done yet: the service cannot yet sign in by federation without a client secret, and nothing yet writes `db-oauth.json` into the cell's secret.

