# Environments

Root configurations that combine the modules for one environment go here, one directory each,
with one directory for each layer inside it: `infra/envs/<env>/<layer>`. Each layer has its own
state, so the `infra-apply` workflow can plan and apply one layer at a time
(see [`../../docs/infrastructure.md`](../../docs/infrastructure.md)).

| Environment | Layers | Geo |
| --- | --- | --- |
| `uk` | `network` (I-01oa), `private-access` and `interconnect` (I-01ob), `registries` (I-01q) and `control-plane` (I-01ocb) `cell-first` (I-01occ), the first tenant's keys, repositories and administrators, `cells` (I-01va), the tenant's self-hosted database cells, `api` (K-16), the API machine next to each cell, and `authority` (K-17), the one KMS signing key and the secret for its public certificate, and `identities` (K-19c), the rotate-credentials role, managed identity and service account. | `uk` |
| `europe` | The same layers as `uk`, except `workspace-aws`, `lakebase-aws` and `lakebase-access-aws`, because Lakebase is not offered in the geography's AWS region (`infra/lakebase_regions.json`). It takes its modules from `infra/modules`, like `uk`. | `europe` |

Apply order: `network`, `private-access`, `interconnect`, `registries`, `control-plane`, `cell-first`, `workspace-aws`, `workspace-azure`, `lakebase-aws`, `lakebase-azure`, `cells`, `api`, `public-name`, `lakebase-access-aws`, `lakebase-access-azure`, `authority`, `identities`. It is written once, in each environment's `lifecycle.json`, with the steps that are not OpenTofu: the etcd image and Flatcar are published between `registries` and `control-plane` (the kept release, then the AWS, Azure and Google Cloud images made from it), and the postgres and API images after `cell-first`. A test keeps this line, `lifecycle.json` and `docs/infrastructure.md` the same. Destroy in the reverse order. Each later layer reads the networks layer's outputs from its state (`uk/network`).

Apply order (europe): `network`, `private-access`, `interconnect`, `registries`, `control-plane`, `cell-first`, `workspace-azure`, `lakebase-azure`, `cells`, `api`, `public-name`, `lakebase-access-azure`, `authority`, `identities`. It is the order above without the three AWS Lakebase layers. Each later layer reads the networks layer's outputs from its state (`europe/network`).

A layer's `backend "s3" {}` block is empty on purpose: the workflow supplies the bucket, region
and a state path of `<env>/<layer>`. Nothing secret is written in a layer. Secrets reach it as
`TF_VAR_<name>` secrets of the GitHub environment.

Secrets and identifiers a layer takes:

| Layer | Variable | Set as | Notes |
| --- | --- | --- | --- |
| `uk/network`, `uk/private-access`, `uk/interconnect` | `azure_subscription_id` | `TF_VAR_azure_subscription_id` secret | The Azure provider needs the subscription named. It is an account identifier, not a credential. |
| `uk/registries` | `azure_subscription_id`, `state_bucket` | as above | The Azure provider makes the Flatcar import's storage account and resource group (I-01sc). |
| `uk/private-access`, `uk/interconnect` | `state_bucket` | `TF_VAR_state_bucket` secret | The bucket that holds the state, to read the networks layer. It names a bucket, it is not a credential. |
| `uk/control-plane` | `azure_subscription_id`, `state_bucket` | as above | |
| `uk/control-plane` | `administrator_ssh_public_key` | `TF_VAR_administrator_ssh_public_key` secret | A public key for the Azure members' administrator. |
| `uk/cell-first` | `azure_subscription_id`, `state_bucket` | as above | |
| `uk/cell-first` | `postgres_image_digest` | `TF_VAR_postgres_image_digest` secret | The PostgreSQL node image's digest, `sha256:` and 64 hex digits. No tags. |
| `uk/cell-first` | `azure_administrator_object_id`, `azure_administrator_name` | `TF_VAR_azure_administrator_object_id`, `TF_VAR_azure_administrator_name` secrets | The Entra group that administers the tenant's PostgreSQL servers. A person makes it (`docs/infrastructure.md`). A group's id and name are not credentials. |
| `uk/cells` | `azure_subscription_id`, `state_bucket`, `administrator_ssh_public_key` | as for the control plane | The same secrets as the control plane. |
| `uk/api` | `azure_subscription_id`, `state_bucket`, `administrator_ssh_public_key` | as for the control plane | The same secrets as the cells. |
| `uk/api` | `client_cidrs` | a variable, not a secret | Private ranges that may call the API's public port, 8443. None by default. |
| `uk/interconnect` | `preshared_keys` | `TF_VAR_preshared_keys` secret | The one real secret. A JSON map of tunnel name to key, below. |

`TF_VAR_preshared_keys` holds one key for each of these names. Each key is 32 to 64 letters and
digits, and no two are the same:

```json
{"aws-azure-0": "…", "aws-azure-1": "…", "aws-gcp-0": "…", "aws-gcp-1": "…", "aws-gcp-2": "…",
 "aws-gcp-3": "…", "azure-gcp-0": "…", "azure-gcp-1": "…"}
```

Make them with, for example, `openssl rand -hex 24` (48 characters), once for each name.

The `private-access` layer makes the Azure container registry (Premium) and Key Vault, both with no public access. Machines reach them through private endpoints only. The apply runner cannot reach the Key Vault's data plane, so a later layer that writes secrets into it needs a way in (I-01oc).

The Google Cloud provider takes its project from the federated sign-in. The AWS provider takes
its region from `modules/regions`.

Each environment names its geo in `deployment.json`:

```json
{"geo": "uk"}
```

The geo must be enabled in `../geos.json`. The region guard checks the environment's files
against that geo's regions only. A customer deployed into several geos gets one environment
per geo, each passing its geo to `modules/regions`.

## Register the Azure resource providers once

A run never registers Azure resource providers: the plan identity only reads, and the Azure
provider fails with "does not have the necessary permissions to register Resource Providers"
if it tries. A person registers them once, in the subscription (Subscriptions, Resource
providers in the portal, or `az provider register --namespace <name>`):
`Microsoft.Network`, `Microsoft.Compute`, `Microsoft.Storage`, `Microsoft.KeyVault`,
`Microsoft.ContainerRegistry`, `Microsoft.ManagedIdentity`, `Microsoft.Insights`,
`Microsoft.OperationalInsights`, and `Microsoft.Authorization`. If a plan names another, register that one too.

## The Azure Key Vault's firewall

The Key Vault from `private-access` has its public endpoint switched on, with the firewall on
Deny and no standing address. The `infra-apply` workflow adds each run's own address and takes it
away at the end (see [`../../docs/infrastructure.md`](../../docs/infrastructure.md)). Set the
GitHub variables `AZURE_KEY_VAULT_NAME` and `AZURE_KEY_VAULT_RESOURCE_GROUP` from the layer's
outputs (`azure_key_vault_name`, `azure_key_vault_resource_group_name`) and give both identities
their roles on the vault. Then apply `uk/private-access` again to switch the endpoint on.

## The control plane layer

`uk/registries` makes the private repository for the etcd image in AWS and in Google Cloud
(the Azure registry is made by `private-access`). `uk/control-plane` makes an encryption key
in each cloud, then the five-member etcd cluster over the three clouds. The order is:

1. Apply `uk/registries`.
2. Copy the etcd image into the three repositories (below). The `etcd_repositories` output of
   the registries layer prints the three destinations.
3. Plan, then apply `uk/control-plane`. The members pull the image on first boot.
4. Put the certificates into each member's secret (`certificate_secrets` output) and let the
   members restart. The module makes the secrets and never holds their contents.

**The images are pinned in `infra/images.json`.** It names the etcd image (source, version tag
and digest) and the Flatcar release. The layer reads it, so there are no secrets for them. To
change a version, change the file in a pull request.

- **etcd.** Copy the image named in the manifest to the three repositories (`etcd_repositories`
  output of the registries layer) with a tool that keeps the digest, such as `crane copy <source>@<digest>
  <repository>:<tag>`, and check that `crane digest <repository>:<tag>` gives the manifest's
  digest in each. The `publish-images` workflow does this (see `docs/infrastructure.md`):
  run it from `main` after `uk/registries` is applied.
- **Flatcar on AWS.** The layer looks up the AMI this account imported from the pinned release
  file (I-01sb), owned by `self` and named `ledger-flatcar-<channel>-<version>`, made by running
  `publish-images` with `flatcar-aws` after the `registries` layer is applied.
- **Flatcar on Google Cloud.** The layer looks up the Compute Engine image this project made from
  the pinned release file (I-01sd), named `ledger-flatcar-<channel>-<version with dashes>` (for
  example `ledger-flatcar-stable-4757-2-3`), made by running `publish-images` with `flatcar-gcp`
  after the `registries` layer is applied.
- **Flatcar on Azure.** The layer looks up the managed image this subscription made from the
  pinned release file (I-01sc), named `ledger-flatcar-<channel>-<version>` in the resource group
  `ledger-<geo>-images`. Make it by running `publish-images` with `flatcar-azure` after the
  `registries` layer is applied.

**Azure disk key.** The layer makes a key in the platform Key Vault and a disk encryption set
that uses it. Both the key and its role assignment need the apply identity's roles on the vault
(see the Key Vault section above) and the runner access added by I-01oca.

## The first tenant's cell layer

`uk/cell-first` is for one tenant, `ten_bankofmumanddad` (an example customer), whose id is written in the layer's `main.tf`. Apply it after `control-plane`. It makes what that tenant's database cells need and that nothing else may share:

| Cloud | Made |
| --- | --- |
| AWS | A KMS key and alias of the tenant's own, and an ECR repository `ten_bankofmumanddad/postgres` (tags cannot change, scanned on push, encrypted with that key). |
| Azure | A Key Vault key of the tenant's own in the platform vault, a user-assigned identity and a disk encryption set that may use that key and nothing else. The repository is made by the registry on first push. The administrator is the Entra group you name. |
| Google Cloud | A key ring and key of the tenant's own, an Artifact Registry repository `ten-example-postgres` (tags cannot change), and an administrator service account. |

Its outputs `aws`, `azure` and `gcp` are what the database cells take as inputs, and `postgres_repositories` says where to copy the node image. The cells themselves follow in a later layer. The control plane's keys and this tenant's keys are separate, and a second tenant gets a layer of its own with its own keys.

To publish the Postgres node image: run `publish-postgres-image` (it prints the digest), put the digest in the `postgres` entry of `infra/images.json` in a pull request, set `TF_VAR_postgres_image_digest` to the same digest, apply `uk/cell-first`, then run `publish-images` with `image` set to `postgres`.

## The first tenant's database cells

`uk/cells` makes one self-hosted PostgreSQL cell in each cloud for the tenant that `cell-first` is for: three nodes in three zones, running the node image as a container. Apply it after `cell-first`, once the Postgres image is published to the tenant's repositories (`publish-images` with `image` set to `postgres`). It makes no key, repository or identity: it uses the tenant's own from `cell-first`, and the private endpoints and DNS zones from `private-access` (`reuse_private_access`). It stops with a message if `cell-first` holds a different image digest from `infra/images.json`.

Its sizes are proving sizes (shared-CPU: `t3.medium`, `Standard_B1ms` (one core, to fit the Azure core quota), `e2-medium`) to keep the bill low. Delete the `machine_sizes` lines to use the module's own size table in production. Its outputs give each cell's private host, port and where its administrator's credential is held, never the credential. A Lakebase form follows.

## The API machines

`uk/api` makes one small machine next to each of the tenant's database cells, in each cloud, from `modules/api`. Each has a private address in the `api` tier and no public one, an empty secret and an identity that may read that secret, decrypt with the tenant's key and pull the API image, and nothing else. It stops with a message if `cell-first` holds a different API image digest from `infra/images.json`.

Order, after the cells are applied:

1. Apply `cell-first` again. It now also makes the API image's repositories, and takes the digest from `infra/images.json`, so it needs no variable.
2. Run `publish-images` with `image` set to `api`.
3. Apply `interconnect`, so the API tier may call itself on the internal port (`api-to-api-internal` in `infra/flows.json`). Nothing else moves between the tiers that did not before.
4. Apply `api`. Set `client_cidrs` to the private range you will test from, or leave it empty and test from a machine in the `api` tier.
5. Fill each machine's secret and follow `docs/runbooks/first-entry.md`.

The layer's `apis` output says each machine's cell, private address, ports, where its secret is and which files it must hold. It never holds a secret's contents.

### Managed cells

Set `cell_kind` to `managed` to run each cloud's cell as the cloud's own PostgreSQL service instead (RDS Multi-AZ cluster, Azure zone-redundant flexible server, Cloud SQL regional instance). The default, `self_hosted`, leaves an applied layer unchanged. `cell_kinds`, a map such as `{"aws":"managed"}`, sets the kind of one cloud's cell on its own and wins over `cell_kind` for the cloud it names; a cloud it does not name takes `cell_kind`. Changing the kind **replaces** each cell it changes: the old form is destroyed and the new one made, and no data is carried across. Plan first and read it. The machine sizes above apply to self-hosted cells only. The managed services have no burstable form with standby (a Multi-AZ cluster, zone-redundant high availability and a regional instance all need general-purpose sizes), so a managed cell costs noticeably more than the self-hosted one. Pause or destroy it when you are not using it.

Two things come with the managed kind. The layer makes Azure's private DNS zone for flexible servers (`modules/postgres/azure-dns`), and it lets Cloud SQL's service agent use the tenant's own key. The agent has to exist first. Create it once:

```
gcloud beta services identity create --service=sqladmin.googleapis.com --project=<project>
```

`deletion_protection` (true by default) stops a managed database being deleted. In an environment that `lifecycle.json` marks `disposable`, it is off whatever this says, so there is nothing to apply before a destroy. A disposable environment also keeps no name for later: AWS secrets have no recovery window, key waits are 7 days, ECR repositories empty themselves, the Azure Key Vault is purged, Cloud SQL and Google key rings get a new suffix each time, and the last RDS snapshot is skipped. Any other environment keeps every protection. The flag is read from `lifecycle.json` and is never a variable.


## Databricks endpoints for a Lakebase cell in AWS

`uk/private-access` makes two private endpoints to the Databricks workspace only when the variable `databricks_private_link` is `true` (it is `false` by default, and it is not a secret). They are the workspace endpoint, on 443, which the API machine uses to get its database token, and the endpoint for performance-intensive services, on 5432, which carries the Postgres connection. Both sit in the API tier's subnets. Each takes traffic from the API tier's security group on its one port and nothing else, and has no egress rule. The flows are in `infra/flows.json` under `endpoint_flows`, and the service names for each region are in `infra/databricks_privatelink.json`. A person checks those names against Databricks' PrivateLink table before the first apply. The workspace layer (I-01wc) registers the endpoint ids, which the layer outputs as `databricks_endpoint_ids`, with the Databricks account, and Databricks says to turn private DNS on only once they are registered.

`uk/workspace-aws` (I-01wi) makes the AWS cell's Databricks workspace from `modules/databricks-workspace-aws`, with Private Link and a customer-managed key. It reads `databricks_endpoint_ids` from the private-access state, so `TF_VAR_databricks_private_link` must be `true` when that layer is applied; otherwise the workspace layer stops and says so. Its variables are `state_bucket`, `databricks_account_id` and `owner_email`, each supplied as a `TF_VAR_` secret, and `owner_email` is sensitive with no default (D-26). The Databricks sign-in is not a variable: the workflow gives it to a layer named exactly `workspace-aws` and no other (S-08). Until S-09 is done a person applies it through `infra-apply`.

`uk/workspace-azure` (I-01wj) makes the Azure cell's Databricks workspace from `modules/databricks-workspace-azure`, with Private Link and a customer-managed key in the platform Key Vault. It reads the platform network from the `network` state and the vault from the `private-access` state, and lets only the API tier's subnets reach its endpoints. Its variables are `azure_subscription_id`, `state_bucket`, `databricks_account_id`, `databricks_application_object_id` and `owner_email`, each a `TF_VAR_` secret, and `owner_email` is sensitive with no default (D-26). `workspace_cidr` (default `10.40.0.0/24`) is not a secret and sits outside every range in `infra/address_plan.json`. The Databricks sign-in is given to a layer named exactly `workspace-azure` and no other (S-08). Until S-09 is done a person applies it through `infra-apply`.

**Cell kinds (I-01wfa).** `cell_kind` and `cell_kinds` take `self_hosted`, `managed` or `lakebase`. The one rule for them is `modules/cell-kinds`, which the cells layer and both workspace layers use, so they cannot disagree. It refuses `lakebase` for a cloud whose region in the geo is not in `infra/lakebase_regions.json` (Google Cloud London, AWS Stockholm and Google Cloud Finland today); the region guard cannot see a kind that arrives as a `TF_VAR_` secret, so the layers check it at plan time. A workspace layer makes a workspace only for a cloud whose kind is `lakebase`, and nothing otherwise. The cells layer runs a `lakebase` cell by reading the project's host, port and principal reference from the `lakebase-aws` or `lakebase-azure` layer's state (I-01wfc). It refuses the cell unless that layer says its workspace uses Private Link and a customer-managed key, and it refuses `lakebase` for Google Cloud. Each cloud's cell is gated by its own kind alone, so changing one cloud's kind replaces that cell only. The cells layer holds no Databricks credential. The module has a `tofu test` file that goes through every mixture of the three kinds across the three clouds. One thing is not yet true: the workspace layers still need `TF_VAR_owner_email`, `TF_VAR_databricks_account_id` and the Databricks secrets even when no cell is Lakebase, because the variables have no default and the credential script fails without its host and client id. I-01wfb is where that gets settled.

**Lakebase access (I-01wfd).** `lakebase-access-aws` and `lakebase-access-azure` come after `api`. Each makes the Databricks service principal of that cloud's API machine at the account (`modules/databricks-principals`) and its permission on the cell's project inside the workspace (`modules/databricks-project-access`), and only when the cloud's kind is `lakebase`. They read the workspace, Lakebase and api layers from state; the api layer's `machines` output gives the machine's identity. `federation_allowed` and `project_managers` have no default: the first says whether the account lets the machine sign in by federation (otherwise a client secret is made, decision D-28), the second names who keeps control of the project, so it is the `TF_VAR_project_managers` secret. The principal's Postgres role is K-24bj. Nothing is applied by this task.

## Choosing the kind of each cell (I-01wfe)

Each cloud's cell is run by someone: you (`self_hosted`, the default), the cloud (`managed`: RDS, Azure flexible server, Cloud SQL) or Databricks (`lakebase`). Any mixture works, one kind per cloud, set with `TF_VAR_cell_kind` for all clouds and `TF_VAR_cell_kinds` for one at a time, for example `{"aws":"lakebase","azure":"managed"}`. Give every layer that reads a kind the same values: the cells layer, both workspace layers, both Lakebase layers and both access layers all use `modules/cell-kinds`, so they agree or refuse together.

| Kind | Layers that make something for that cloud |
| --- | --- |
| `self_hosted` or `managed` | `cells` only |
| `lakebase` (AWS or Azure) | `workspace-<cloud>`, `lakebase-<cloud>`, `lakebase-access-<cloud>`, and `cells` reads the project from state |

Google Cloud cannot be `lakebase`, and a region not in `infra/lakebase_regions.json` is refused. The layers run in the order in `lifecycle.json`: the workspace and Lakebase layers before `cells`, the access layers after `api`. A layer for a cloud that is not Lakebase makes nothing, but the workspace and access layers still need their no-default variables (and the Databricks secrets, unless none are set) when they are applied.

To move one cloud from one kind to another, change that cloud's entry in `cell_kinds` and apply the layers in order. Only that cloud's cell is replaced: the old kind is destroyed and the new one made, with no data carried across, so move a cloud that holds data only after taking a copy. Moving to `lakebase` makes the workspace, project and principal first, then the cells layer drops the old cell. Moving away from `lakebase` makes the new cell and leaves the Databricks layers to be destroyed with the environment or by hand. The test `tests/test_cell_kinds.py` goes through all 27 mixtures. Nothing here is applied by a test.

## The `europe` environment

`infra/envs/europe` is a live environment in the `europe` geography (`deployment.json`), made the same way as `uk`: the same layers, the same modules in `infra/modules`, the same data files in `infra`, and a geo that comes only from `deployment.json`. A test (`tests/test_envs.py`) keeps each shared layer's files the same in both. The one difference is that it has no `workspace-aws`, `lakebase-aws` or `lakebase-access-aws` layer, because Lakebase is not offered in the geography's AWS region, so an AWS cell there is `self_hosted` or `managed`. State keys start with `europe/`. Nothing in it is applied by an agent: a person applies each layer through the credentialed workflows.
