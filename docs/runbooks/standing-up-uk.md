# Standing up the UK environment

## Overview

You do about a dozen things by hand once, then two workflow dispatches build the whole UK environment. Everything here comes from the repository's other runbooks and [Credentialed workflows](../credentialed-workflows.md), as of 10 December 2026. **Every value below is an example.** Real account ids, ARNs, tenant ids and keys go only into GitHub secrets, never into the repository, an issue or a pull request, because the repository is public.

**What you end up with:** a private network across AWS `eu-west-2`, Azure `uksouth` and Google Cloud `europe-west2`, joined by VPN; a five-member etcd control plane; one three-node PostgreSQL cell per cloud; one API machine per cloud; a KMS-held signing authority; and the rotation identities that keep certificates fresh. The cells are self-hosted by default, which needs no live Databricks account.

**The order:**

1. Lock down the repository and create the GitHub environments (Part 1).
2. Create the plan store and the state bucket, then each cloud's trust and roles (Parts 1 and 2).
3. Enter the secrets and variables (Part 3).
4. Dispatch `infra-environment` with `up`, publish images when it stops, dispatch it again (Part 4).
5. Issue credentials, apply the schema, make a first entry (Part 5).
6. Optional: put one public name in front of the cells (Part 5).

**What the workflows will not do for you:** run the identity-rights scripts, create the Entra group, register Azure resource providers, enter GitHub secrets, or fill `tokens.json` in a non-proving environment. Those are yours.

**Before you start, have:** an AWS account, an Azure subscription and a Google Cloud project, each with owner-level access for the one-off setup; the `aws`, `az`, `gcloud` and `gh` command line tools signed in; `openssl`, `jq` and `curl`; and the GitHub account that owns the repository (these workflows run only for the owner).

## Part 1: GitHub, the plan store and the state bucket

**1. Lock down the repository** (Settings, as owner):

- Actions, General: require approval for all outside collaborators; read-only workflow permissions; do not let Actions approve pull requests.
- Code security: secret scanning with push protection, Dependabot alerts and updates, private vulnerability reporting.
- A ruleset for `main`: pull request required, code-owner review required, status checks required, no force pushes, no deletion. A sole owner cannot approve their own pull request, so add yourself to the bypass list until there is a second reviewer.
- Moderation, Interaction limits: collaborators only.

**2. Create the GitHub environments** (Settings, Environments). Names must match exactly. Limit each to the `main` branch.

| Environment | Required reviewer | Used by |
| --- | --- | --- |
| `infra-plan` | optional | read-only plans, and the `leftovers` check after a teardown |
| `infra-apply` | you (add a second person and "Prevent self-review" when you have one) | `infra-apply`, `infra-environment`, `publish-images` |
| `rotate-credentials` | you | `rotate-credentials`, `lakebase-administrator` |
| `renew-certificate` | **none** (a schedule cannot be approved) | only if you do the public name on Azure, Part 5 |

**3. Find out which OIDC subject your repository sends.** You need this for every cloud trust below:

```
gh api repos/UstDoesTech/OpenLedgerKernel/actions/oidc/customization/sub
```

If it says `"use_immutable_subject": true`, use the `sub_claim_prefix` it prints (it carries owner and repository ids) wherever this guide writes `repo:UstDoesTech/OpenLedgerKernel`. Otherwise AWS refuses the plain form with "Not authorized to perform sts:AssumeRoleWithWebIdentity".

**4. Create the plan store.** Plan text lists resource names, so it goes to a private bucket, never the public log. Use a separate bucket in the same region as `AWS_REGION`.

```
BUCKET=ledger-uk-plan-store-example     # must be globally unique
REGION=eu-west-2

aws s3api create-bucket --bucket "$BUCKET" --region "$REGION" \
  --create-bucket-configuration LocationConstraint="$REGION"
aws s3api put-public-access-block --bucket "$BUCKET" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-encryption --bucket "$BUCKET" --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
aws s3api put-bucket-ownership-controls --bucket "$BUCKET" \
  --ownership-controls 'Rules=[{ObjectOwnership=BucketOwnerEnforced}]'
aws s3api put-bucket-policy --bucket "$BUCKET" --policy '{"Version":"2012-10-17","Statement":[{
  "Sid":"TlsOnly","Effect":"Deny","Principal":"*","Action":"s3:*",
  "Resource":["arn:aws:s3:::'"$BUCKET"'","arn:aws:s3:::'"$BUCKET"'/*"],
  "Condition":{"Bool":{"aws:SecureTransport":"false"}}}]}'
aws s3api put-bucket-lifecycle-configuration --bucket "$BUCKET" --lifecycle-configuration \
  '{"Rules":[{"ID":"expire-plans","Status":"Enabled","Filter":{"Prefix":"plans/"},"Expiration":{"Days":90}}]}'
```

Use the default `AES256` encryption (not a KMS key) and leave versioning off. Give your own sign-in `s3:GetObject` on `plans/*` and `s3:ListBucket`, so you can read plans. The two AWS roles get write-only access to `plans/*` in Part 2.

**5. Create the OpenTofu state bucket.** The repository's runbooks assume it exists but do not give commands, so these are a suggestion. It can be the same bucket under another prefix, but a separate one keeps plan readers away from state.

```
STATE=ledger-uk-tofu-state-example
aws s3api create-bucket --bucket "$STATE" --region eu-west-2 \
  --create-bucket-configuration LocationConstraint=eu-west-2
aws s3api put-public-access-block --bucket "$STATE" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
aws s3api put-bucket-versioning --bucket "$STATE" --versioning-configuration Status=Enabled
aws s3api put-bucket-encryption --bucket "$STATE" --server-side-encryption-configuration \
  '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"}}]}'
```

The workflow writes each layer's state at `<env>/<layer>` with no extension, for example `uk/network`. If you ever bring existing state, check the keys with `aws s3 ls s3://$STATE/ --recursive` first, or the plan will see empty state and plan to create everything.

## Part 2: Cloud trust and roles

Each cloud trusts exactly one GitHub environment per identity, with no wildcard in the subject. No cloud credential is ever stored in GitHub: the runs exchange GitHub's identity token. Create two identities per cloud, `infra-plan` (read only) and `infra-apply`. The commands below follow the repository's runbooks. The runbooks give the rules but not every command, so some commands here are suggestions.

### AWS

1. IAM, Identity providers: add an OpenID Connect provider with URL `https://token.actions.githubusercontent.com` and audience `sts.amazonaws.com`.
2. Create two roles. Trust policy for `infra-apply` (for `infra-plan`, end the last line with `:environment:infra-plan`):

```
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": {"Federated": "arn:aws:iam::123456789012:oidc-provider/token.actions.githubusercontent.com"},
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {"StringEquals": {
      "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
      "token.actions.githubusercontent.com:sub": "repo:UstDoesTech/OpenLedgerKernel:environment:infra-apply"
    }}
  }]
}
```

3. Permissions. `infra-plan`: the managed policy `ReadOnlyAccess`, read on the state bucket, and `s3:PutObject` on `arn:aws:s3:::ledger-uk-plan-store-example/plans/*`. `infra-apply`: broad rights to create networks, VPN, instances, KMS keys, secrets and roles, plus read, write and delete on the state bucket (the lock file needs write and delete), plus `s3:PutObject` on the plan store prefix. For a first build, `AdministratorAccess` is the least friction; the repository itself calls this role wide and relies on the approval, the trust condition and your account's region controls to limit it. Narrow it once the environment is stable.
4. Maximum session: 4 hours for `infra-apply` (VPN gateways are slow), 1 hour for `infra-plan`.
5. Run the identity-rights script once. It prints the policy until you add `--apply`:

```
scripts/identity_rights_aws.sh infra-apply            # read what it would do
scripts/identity_rights_aws.sh infra-apply --apply
```

### Azure

1. Register the resource providers once, because a run never does: `Microsoft.Network`, `Microsoft.Compute`, `Microsoft.Storage`, `Microsoft.KeyVault`, `Microsoft.ContainerRegistry`, `Microsoft.ManagedIdentity`, `Microsoft.Insights`, `Microsoft.OperationalInsights`, `Microsoft.Authorization`. For each: `az provider register --namespace Microsoft.Network`.
2. Create two app registrations with **no client secret**, and a service principal for each:

```
az ad app create --display-name infra-apply --query appId -o tsv
az ad sp create --id <appId>
```

3. Add a federated credential to each (use the `sub_claim_prefix` from Part 1 if your repository sends the immutable subject):

```
az ad app federated-credential create --id <appId> --parameters '{
  "name": "infra-apply",
  "issuer": "https://token.actions.githubusercontent.com",
  "subject": "repo:UstDoesTech/OpenLedgerKernel:environment:infra-apply",
  "audiences": ["api://AzureADTokenExchange"]}'
```

4. Role assignments on the subscription:

| Identity | Roles |
| --- | --- |
| `infra-plan` | `Reader`, `Storage Queue Data Reader`, `Storage Blob Data Reader` |
| `infra-apply` | `Contributor`, `User Access Administrator`, `Storage Queue Data Contributor`, `Storage Blob Data Contributor` |

5. Give `infra-plan` the narrow custom role that lets a plan read VPN shared keys. Without it the `interconnect` plan fails with a misleading 500. Scope it to the resource group that will hold the connections, so create that group's role after the `network` layer has made it, or scope it to the subscription if you prefer:

```
az role definition create --role-definition '{
  "Name": "VPN shared key reader",
  "Description": "Read VPN connection shared keys so tofu plan can refresh connections",
  "Actions": ["Microsoft.Network/connections/sharedKey/action", "Microsoft.Network/connections/sharedKey/read"],
  "AssignableScopes": ["/subscriptions/00000000-0000-0000-0000-000000000003"]}'
az role assignment create --assignee <infra-plan appId> --role "VPN shared key reader" \
  --scope /subscriptions/00000000-0000-0000-0000-000000000003
```

6. Make the Entra group that administers the tenant's PostgreSQL servers, and note its object id:

```
az ad group create --display-name "Example tenant database administrators" --mail-nickname example-db-admins
az ad group show --group "Example tenant database administrators" --query id -o tsv
```

7. Run the identity-rights script, then remove `User Access Administrator` from `infra-apply`. The custom role replaces it:

```
scripts/identity_rights_azure.sh <subscription id> <infra-apply object id>            # read it
scripts/identity_rights_azure.sh <subscription id> <infra-apply object id> --apply
```

8. Key Vault roles come later, after the `private-access` layer exists (Part 4, stop 1).

### Google Cloud

1. Enable the Cloud Asset API in the project (the post-teardown leftovers check needs it), and the APIs the layers use. A first plan names any that are missing.
2. Create a workload identity pool and an OIDC provider. The condition below already includes `rotate-credentials`, which saves a later edit:

```
gcloud iam workload-identity-pools create github --location=global --project=example-project
gcloud iam workload-identity-pools providers create-oidc github --location=global \
  --workload-identity-pool=github --project=example-project \
  --issuer-uri=https://token.actions.githubusercontent.com \
  --attribute-mapping='google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.environment=assertion.environment' \
  --attribute-condition="assertion.repository == 'UstDoesTech/OpenLedgerKernel' && assertion.environment in ['infra-plan','infra-apply','rotate-credentials']"
```

3. Two service accounts. `infra-plan`: `roles/viewer`, plus `roles/cloudasset.viewer` if Viewer is not enough for the leftovers check. `infra-apply`: broad rights over the project (for a proving environment `roles/owner` is simplest; narrow it later).
4. Let each environment act as its service account only:

```
gcloud iam service-accounts add-iam-policy-binding infra-apply@example-project.iam.gserviceaccount.com \
  --role roles/iam.workloadIdentityUser \
  --member "principalSet://iam.googleapis.com/projects/123456789012/locations/global/workloadIdentityPools/github/attribute.environment/infra-apply"
```

Repeat for `infra-plan`.

5. Run the identity-rights script:

```
scripts/identity_rights_gcp.sh example-project infra-apply@example-project.iam.gserviceaccount.com            # read it
scripts/identity_rights_gcp.sh example-project infra-apply@example-project.iam.gserviceaccount.com --apply
```

6. For a managed Google Cloud cell only: `gcloud beta services identity create --service=sqladmin.googleapis.com --project=example-project`. Not needed for the default self-hosted cells.

### Quotas to check

The proving machine sizes are shared-CPU (`t3.medium`, `Standard_B1ms`, `e2-medium`). The `uk/cells` layer notes the Azure `B1ms` size is chosen to fit the core quota, so check your regional vCPU quota in all three clouds before the first `up`.

## Part 3: Secrets and variables, with example values

Anything that identifies your accounts is a **secret**, not a variable, because GitHub prints variables in full in a public log. Set each on the environment named in the heading, not on the repository. Only secrets whose names start `TF_VAR_` reach OpenTofu; the workflow lowercases the rest of the name. **Every value in the Example column is made up.**

### Environment `infra-apply`: connection secrets

| Secret | What it is | Example |
| --- | --- | --- |
| `AWS_ROLE_ARN` | The `infra-apply` role | `arn:aws:iam::123456789012:role/infra-apply` |
| `PLAN_STORE` | Private bucket and prefix for logs, no trailing slash | `s3://ledger-uk-plan-store-example/plans` |
| `TOFU_BACKEND_CONFIG` | Backend settings, one per line. No `key`: the workflow adds `<env>/<layer>` | see below |
| `AZURE_CLIENT_ID` | `infra-apply` app registration | `00000000-0000-0000-0000-000000000001` |
| `AZURE_TENANT_ID` | Your Entra tenant | `00000000-0000-0000-0000-000000000002` |
| `AZURE_SUBSCRIPTION_ID` | The subscription | `00000000-0000-0000-0000-000000000003` |
| `GCP_WORKLOAD_IDENTITY_PROVIDER` | Full provider path | `projects/123456789012/locations/global/workloadIdentityPools/github/providers/github` |
| `GCP_SERVICE_ACCOUNT` | `infra-apply` service account | `infra-apply@example-project.iam.gserviceaccount.com` |
| `AZURE_KEY_VAULT_NAME` | Added after `private-access` is applied (its output `azure_key_vault_name`) | `kv-example-uk-0001` |
| `AZURE_KEY_VAULT_RESOURCE_GROUP` | Same, output `azure_key_vault_resource_group_name` | `ledger-uk-platform-example` |

`TOFU_BACKEND_CONFIG` value:

```
bucket = "ledger-uk-tofu-state-example"
region = "eu-west-2"
use_lockfile = true
encrypt = true
```

Variables on the same environment: `AWS_REGION` = `eu-west-2`. Leave `TOFU_STATE_KEY_NAME` unset (it defaults to `key`; it is `prefix` only for Google Cloud Storage state).

A run skips Azure when `AZURE_CLIENT_ID` is empty and Google Cloud when `GCP_WORKLOAD_IDENTITY_PROVIDER` is empty, so a half-set environment fails quietly in a way that looks like a missing layer. Set all three clouds.

### Environment `infra-plan`: the same names

Set the same ten secret names and `AWS_REGION` with the **plan** identities' values (`arn:aws:iam::123456789012:role/infra-plan`, and so on). `PLAN_STORE`, `TOFU_BACKEND_CONFIG` and the subscription and tenant ids are the same values. The plan identities need the `TF_VAR_` secrets too, because a plan reads the same inputs; the simplest way is to set each `TF_VAR_` secret below on both environments.

### Environment `infra-apply`: inputs to the layers (`TF_VAR_`)

These are what `up` needs for a default build with self-hosted cells.

| Secret | Read by layers | Example |
| --- | --- | --- |
| `TF_VAR_azure_subscription_id` | network, private-access, interconnect, registries, control-plane, cell-first, workspace-azure, cells, api, lakebase-access-azure, identities | `00000000-0000-0000-0000-000000000003` |
| `TF_VAR_state_bucket` | almost every layer, to read earlier layers' state | `ledger-uk-tofu-state-example` |
| `TF_VAR_preshared_keys` | interconnect | JSON map, see below |
| `TF_VAR_administrator_ssh_public_key` | control-plane, cells, api | `ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIExampleExampleExampleExampleExample ledger-admin` |
| `TF_VAR_postgres_image_digest` | cell-first | `sha256:` and 64 hex digits, copied from the `postgres` entry of `infra/images.json` (no tags) |
| `TF_VAR_azure_administrator_object_id` | cell-first | `00000000-0000-0000-0000-000000000004` (the Entra group's object id) |
| `TF_VAR_azure_administrator_name` | cell-first | `Example tenant database administrators` |
| `TF_VAR_plan_store` | identities | `s3://ledger-uk-plan-store-example/plans` |
| `TF_VAR_workload_identity_pool` | identities | `github` (the pool id from Part 2) |

`TF_VAR_preshared_keys` is one key per tunnel, each 32 to 64 letters and digits, none repeated. Make and store it in one step:

```
keys=$(for n in aws-azure-0 aws-azure-1 aws-gcp-0 aws-gcp-1 aws-gcp-2 aws-gcp-3 azure-gcp-0 azure-gcp-1; do
  printf '%s\t%s\n' "$n" "$(openssl rand -hex 24)"; done | jq -Rn '[inputs | split("\t") | {(.[0]): .[1]}] | add')
gh secret set TF_VAR_preshared_keys --env infra-apply --body "$keys"
```

The shape it produces (example keys; do not use these):

```
{"aws-azure-0":"3f9a1c7e5b2d48a60c1e9f73ab5d2e8c41f7a0b69d3c5e12", "aws-azure-1":"…", "aws-gcp-0":"…", "aws-gcp-1":"…",
 "aws-gcp-2":"…", "aws-gcp-3":"…", "azure-gcp-0":"…", "azure-gcp-1":"…"}
```

### Placeholders for the Databricks layers

`lifecycle.json` for `uk` includes `workspace-aws`, `workspace-azure`, `lakebase-*` and `lakebase-access-*`. With the default self-hosted cells they make nothing, but their variables have no defaults, so `up` still needs a value for each. Set these placeholders and leave every `DATABRICKS_*` secret **unset**, so those layers receive no Databricks credential. This combination has not been run. If the first `up` stops at one of these layers, read its log in the plan store. The repository's own notes disagree on whether the credential script tolerates the empty case, and the more recent text says it does.

| Secret | Example |
| --- | --- |
| `TF_VAR_databricks_account_id` | `00000000-0000-0000-0000-000000000005` |
| `TF_VAR_databricks_application_object_id` | `00000000-0000-0000-0000-000000000006` |
| `TF_VAR_owner_email` | `owner@example.com` |
| `TF_VAR_federation_allowed` | `false` |
| `TF_VAR_project_managers` | `[{"user_name":"owner@example.com"}]` |

### Optional switches (also `TF_VAR_` secrets on `infra-apply`)

| Secret | Default | When to set it |
| --- | --- | --- |
| `TF_VAR_client_cidrs` | none | JSON list of private ranges allowed to call the API's port 8443, for example `["10.250.0.0/24"]`. Leave empty and test from a machine inside the `api` tier. |
| `TF_VAR_cell_kind` / `TF_VAR_cell_kinds` | `self_hosted` | `managed` for RDS, Azure flexible server or Cloud SQL (costs noticeably more); `{"aws":"lakebase","azure":"managed"}` for a mix. Google Cloud cannot be `lakebase`. |
| `TF_VAR_migrate_database` | `false` | `true` for the first apply of `api`, so the machine applies the ledger schema on first boot (Part 5) |
| `TF_VAR_create_database_role` | `false` | `true` only for a managed cell's one-off role step; delete it afterwards |
| `TF_VAR_rotation_identity_email` | empty | Only for a managed Google Cloud cell: set to the `identities` layer's `service_account` output after it is applied, then apply `api` again |
| `TF_VAR_public_name` and the Cloudflare secrets | none | Only for the public name (Part 5) |

### Environment `rotate-credentials`

Needed for Part 5. Create it now, limited to `main`, with you as reviewer. Four values come from the `identities` layer's `environment_secrets` output after `up` finishes, so set them then:

| Secret | Source |
| --- | --- |
| `AWS_ROLE_ARN` | `identities` output, for example `arn:aws:iam::123456789012:role/rotate-credentials` |
| `AZURE_CLIENT_ID`, `AZURE_TENANT_ID` | `identities` output (a managed identity's client id and your tenant) |
| `GCP_SERVICE_ACCOUNT` | `identities` output, for example `rotate-credentials@example-project.iam.gserviceaccount.com` |
| `PLAN_STORE`, `TOFU_BACKEND_CONFIG`, `AZURE_SUBSCRIPTION_ID`, `GCP_WORKLOAD_IDENTITY_PROVIDER` | the same values as `infra-apply` |
| `AZURE_KEY_VAULT_NAME`, `AZURE_KEY_VAULT_RESOURCE_GROUP` | the same values as `infra-apply`; without them the run cannot open the vault's firewall and fails with "blocked by a firewall" |

Variable: `AWS_REGION` = `eu-west-2`.

### Setting them without clicking

Each secret is one command, so put the values in a file you keep outside the repository and loop over it:

```
gh secret set TF_VAR_state_bucket --env infra-apply --body ledger-uk-tofu-state-example
gh variable set AWS_REGION --env infra-apply --body eu-west-2
```

Use `--env infra-plan` for the second copy.

## Part 4: Build it

All dispatches run from `main`, by the repository owner only, and print counts only. Never cancel a run part-way: VPN gateways are slow, and Azure's is the slowest. Do not run `infra-apply` on the environment while `infra-environment` runs, because they share state.

### Step A: the first two layers by hand

The Azure Key Vault from `private-access` needs roles and two secrets before later layers can use it, so apply the first two layers on their own.

```
gh workflow run infra-apply.yml -f env=uk -f layer=network -f action=plan
# read the plan in the plan store, then:
gh workflow run infra-apply.yml -f env=uk -f layer=network -f action=apply     # approve infra-apply
gh workflow run infra-apply.yml -f env=uk -f layer=private-access -f action=plan
gh workflow run infra-apply.yml -f env=uk -f layer=private-access -f action=apply
```

Read each plan before you approve: `aws s3 cp s3://ledger-uk-plan-store-example/plans/<run id>/plan/plan.txt -`. On your first run, also read the public log step by step for anything that is not masked. The sign-in actions write their own lines, and this is the one check the tests cannot make.

Then:

1. Read the layer's outputs `azure_key_vault_name` and `azure_key_vault_resource_group_name`, and set them as `AZURE_KEY_VAULT_NAME` and `AZURE_KEY_VAULT_RESOURCE_GROUP` on `infra-apply` and `infra-plan`.
2. Give each identity its roles on the vault only:

| Identity | Roles on the vault |
| --- | --- |
| `infra-plan` | `Key Vault Contributor`, `Key Vault Reader`, `Key Vault Secrets User` |
| `infra-apply` | `Key Vault Contributor`, `Key Vault Secrets Officer`, `Key Vault Crypto Officer` |

```
az role assignment create --assignee <infra-apply appId> --role "Key Vault Secrets Officer" \
  --scope /subscriptions/00000000-0000-0000-0000-000000000003/resourceGroups/<vault group>/providers/Microsoft.KeyVault/vaults/<vault name>
```

3. Apply `private-access` again, which switches the vault's public endpoint on with the firewall on Deny. Each run adds its own address to the firewall and a last step removes it, even after a failure. If a removal fails, the run warns and you remove it with `az keyvault network-rule remove`.

### Step B: see the order, then stand it up

```
gh workflow run infra-environment.yml -f env=uk -f action=list      # no approval, touches nothing
gh workflow run infra-environment.yml -f env=uk -f action=up        # approve infra-apply once
```

You approve the list once, not each layer, because a plan for the whole environment cannot be shown first: later layers read earlier layers' state. For each layer it plans, skips a layer with nothing to change, and applies the saved plan otherwise. These are the layers, in order:

| Layer | Makes |
| --- | --- |
| `network` | The three clouds' networks, tiers and flow rules |
| `private-access` | Azure container registry and Key Vault, private endpoints |
| `interconnect` | The eight VPN tunnels between the clouds |
| `registries` | Private image repositories, Flatcar import buckets and storage |
| `control-plane` | The five-member etcd cluster across the three clouds |
| `cell-first` | The first tenant's keys, repositories and database administrators |
| `workspace-*`, `lakebase-*` | Nothing with self-hosted cells (see the placeholders in Part 3) |
| `cells` | One three-node PostgreSQL cell per cloud |
| `api` | One API machine and empty secret per cloud |
| `public-name` | Nothing unless `TF_VAR_public_name` is set |
| `lakebase-access-*` | Nothing with self-hosted cells |
| `authority` | The KMS signing key and the secret for its public certificate |
| `identities` | The `rotate-credentials` role, managed identity and service account |

### Step C: the stops, and what to do at each

The workflow stops, says why, and carries on from where it stopped when you dispatch it again. Finished layers have nothing to change.

| It stops at | Do this, then run `up` again |
| --- | --- |
| An image is not published yet | Run `publish-images` with the image it names. Publish in this order: `etcd`, `flatcar`, `flatcar-aws`, `flatcar-azure`, `flatcar-gcp` (all after `registries`), then `postgres` and `api` (after `cell-first`). If a digest in `infra/images.json` is new, merge the pull request that adds it first. |
| A layer would destroy or replace something | Read the plan in the plan store. If you mean it, use `infra-apply` for that layer. |
| A layer failed | Read its log in the plan store: `aws s3 cp s3://ledger-uk-plan-store-example/plans/<run id>/plan/ - --recursive` (or `.../apply/`). The public log holds counts only. |
| The session ran out | Nothing to fix. A very slow environment may need a second run. |

Publishing, each as one dispatch you approve:

```
for image in etcd flatcar flatcar-aws flatcar-azure flatcar-gcp; do
  gh workflow run publish-images.yml -f env=uk -f image=$image   # approve each, wait for it to finish
done
```

`flatcar` keeps the three pinned release files as a GitHub Release. The three `flatcar-*` runs import them into an AMI, an Azure managed image and a Compute Engine image. Each checks the file against the sha256 in `infra/images.json` and never replaces an image that exists.

For `postgres` and `api`, the images are pulled from `ghcr.io/ustdoestech/openledgerkernel/...` by the digests in `infra/images.json` and copied to each cloud's registry, which then checks every copy's digest. If those digests are the ones you want, only run `publish-images`. If you changed the source, run `publish-postgres-image` or `publish-api-image` first. Each prints the digest to put in `infra/images.json` through a pull request. For Postgres also set `TF_VAR_postgres_image_digest` to the same value before `cell-first` is applied, and apply `cell-first` again after the `api` digest is recorded so it makes the API repositories.

### Step D: after `up` finishes

1. Read the `identities` layer's output `environment_secrets` and set the four values on `rotate-credentials` (Part 3).
2. ``If a layer fails on a missing image, the matching Flatcar import in Step C did not finish. Run that `publish-images` agai```n`.
3. For a **disposable** environment (`uk` is marked disposable in `lifecycle.json`), every protection is off and nothing keeps a name for later. Teardown is `down` with the name typed again, covered at the end.

## Part 5: Make it work end to end

After `up`, the infrastructure exists but the API machines are waiting for certificates, credentials and a schema. Do these in order.

### 1. Issue certificates and credentials (`rotate-credentials`)

Set the four identifiers from the `identities` output on the `rotate-credentials` environment first (Part 3). If the AWS cell's secrets use a customer key rather than the account default, also set `TF_VAR_encryption_arn` (find it with `aws secretsmanager describe-secret --secret-id <cell>/administrator --query KmsKeyId --output text`; leave it unset if that prints `None` or `aws/secretsmanager`).

The first time, run it twice. A self-hosted primary cannot start until its certificates exist, and it then writes its own `db.conn`.

```
gh workflow run rotate-credentials.yml -f env=uk -f kind=all -f proving=false     # approve rotate-credentials
# wait about five minutes for the primaries to start
gh workflow run rotate-credentials.yml -f env=uk -f kind=all -f proving=true      # makes a test token and test user
```

The second run should print a line ending `cells still missing a file: 0`. `proving` is for a proving environment only: it makes one fresh token for the tenant and a test user for the basic UI. In any other environment, write `tokens.json` into each cell's secret yourself. Leave `settle_secs` at 420.

Certificates last 30 days, so run it every 7 days. The repository's weekly schedule (Mondays 05:17 UTC) is set up for `europe`, not `uk`, so for `uk` you dispatch it yourself or change the schedule in a pull request, which is a workflow edit and needs your review.

### 2. Apply the ledger schema

The API refuses to start until the database has the schema. Switching on the one-off unit before the `api` layer is first applied avoids replacing machines later, so the best moment is **before** Step B of Part 4:

```
gh secret set TF_VAR_migrate_database --env infra-apply --body true
gh secret set TF_VAR_migrate_database --env infra-plan  --body true
```

If `api` is already applied, set it, plan `api` (expect no machine change, since machines ignore boot changes), then replace each API machine, one per run, checking its cell is healthy in between:

```
gh workflow run infra-apply.yml -f env=uk -f layer=api -f action=plan -f replace=module.api_aws.aws_instance.api
# read the plan, then action=apply and approve. Repeat with:
#   module.api_azure.azurerm_linux_virtual_machine.api
#   module.api_gcp.google_compute_instance.api
```

In each machine's system log look for `ledger-api: schema ... is at version ...`. Then **delete `TF_VAR_migrate_database`** and plan `api` again: a machine that has the setting holds a role that can change the schema. A self-hosted cell needs no `create_database_role`: the node agent on each primary makes the application role itself.

### 3. Make the first entry

The API machines have no public address, and port 8443 is open only to the ranges in `api_client_cidrs`. A GitHub runner cannot reach them. Run this from your VPN or from a small machine inside the `api` tier whose range you set in `TF_VAR_client_cidrs`.

1. Check each cell: `curl --cacert ca.crt https://<API address>:8443/healthz` should say `"status":"ok"`.
2. Save the `api` layer's `apis` output to `apis.json` and the authority certificate (the `ca.crt` entry of any cell's secret) to `ca.crt`. Save each cell's test token to its own file, in the order of the keys in `apis.json`, reading from the cell's secret without printing it. The commands are in the first-entry runbook.
3. Run:

```
LEDGER_APIS_FILE=apis.json LEDGER_API_CA_FILE=ca.crt \
LEDGER_API_TOKEN_FILES="token-aws token-azure token-gcp" \
scripts/first_entry_check.sh
```

It checks each cell, opens two accounts, makes a transfer, repeats it to prove idempotency, reads both balances, then makes a transfer across each pair of clouds. It prints counts only, ending `steps: N, failed: 0`. Delete the token files afterwards.

### 4. Optional: one public name

Skip this for a private proving environment. It needs a Cloudflare account with load balancing turned on (a paid feature) and a zone you control. The Azure and Google Cloud fronts also cost money while they exist.

| Where | Name | Example |
| --- | --- | --- |
| `infra-apply` secret | `CLOUDFLARE_API_TOKEN` | a token limited to this account and zone (never the DNS token below) |
| `infra-apply` secret | `TF_VAR_public_name` | `api.example.com` |
| `infra-apply` secret | `TF_VAR_cloudflare_account_id` | `0123456789abcdef0123456789abcdef` |
| `infra-apply` secret | `TF_VAR_cloudflare_zone_id` | `fedcba9876543210fedcba9876543210` |
| `infra-apply` secret | `TF_VAR_front_domain_name` | `api.example.com` |
| `infra-apply` secret | `TF_VAR_edge_client_cidrs` | `["198.51.100.7/32"]` (callers allowed through the fronts) |
| `infra-apply` secret | `TF_VAR_open_to_internet` | `true` only after the API machines were replaced with the ranges |

The AWS load balancer front is in the runbook "Putting the AWS API and page on the internet". For Google Cloud add `TF_VAR_front_gcp_enabled=true`, apply `api`, add the certificate's validation CNAME in Cloudflare as DNS only, then set `TF_VAR_front_gcp_certificate_validated=true` and apply `api` again. For Azure Front Door, the order is:

1. Set `TF_VAR_certificate_renewal_enabled=true` and run `scripts/identity_rights_azure.sh` again (it must allow the `Key Vault Certificates Officer` role), then apply `identities`.
2. Create environment `renew-certificate` limited to `main` with **no** reviewers, and give it the secrets and variables below.
3. Dispatch `renew-certificate` with `mode=check`, then set `CERTIFICATE_MODE=renew` and dispatch with `mode=renew`. Expect `certificate: renewed and written, api_secret=updated`.
4. Set `TF_VAR_front_azure_certificate_name`, `TF_VAR_front_azure_proxy_cidrs`, `TF_VAR_front_azure_enabled=true` and `TF_VAR_front_azure_certificate_ready=true`; apply `api`; replace the Azure API machine; apply `public-name`.

| `renew-certificate` secret or variable | Example |
| --- | --- |
| secrets `AZURE_CLIENT_ID`, `AZURE_TENANT_ID` | the `identities` layer's `renew_certificate_secrets` output |
| secrets `AZURE_SUBSCRIPTION_ID`, `AZURE_KEY_VAULT_NAME`, `AZURE_KEY_VAULT_RESOURCE_GROUP` | as on `rotate-credentials` |
| secret `PUBLIC_NAME` | `api.example.com` |
| secret `ACME_EMAIL` | `ops@example.com` |
| secret `CLOUDFLARE_DNS_TOKEN` | a token that edits DNS records in this one zone only |
| variable `CERTIFICATE_SECRET_NAME` | `api-public-cert-example` (a name no vault secret has; also `TF_VAR_front_azure_certificate_name`) |
| variable `API_SECRET_NAME` | the last part of the API secret's id (the `api` layer's `secret_ref`) |
| variable `CERTIFICATE_MODE` | `check` first, then `renew` |
| `TF_VAR_front_azure_proxy_cidrs` (on `infra-apply`) | the ranges in Microsoft's `AzureFrontDoor.Backend` service tag file, for example `["203.0.113.0/24"]` (a documentation range, not a real one) |

The full order, with checks, is in the runbook "Putting one public name in front of the cells". Nothing in the Cloudflare or Front Door path has been run against a live account yet, so the first run is yours.

## Checks, teardown and what is untested

**You have a working environment when:** every layer's last `up` run reports nothing to change; `/healthz` says `ok` on all three API machines; `scripts/first_entry_check.sh` ends `steps: N, failed: 0`; and `rotate-credentials` ran twice with `cells still missing a file: 0`.

**Teardown** (`uk` is marked disposable, so this works). Type the environment name again in `confirm`. It plans a destroy per layer in reverse order, refuses any destroy plan that would add, change or replace something, and asks for approval once:

```
gh workflow run infra-environment.yml -f env=uk -f action=down -f confirm=uk
```

If it stops because a layer "does not match its code", run `up` once and then `down` again. When it finishes, a read-only `leftovers` job lists what each cloud still holds under the tag `ledger_environment=uk` and fails if anything is left. AWS keys waiting out their 7 days and Google Cloud key rings are expected and counted apart. The Flatcar AMI, Azure managed image and Compute Engine image are in no layer's state, so `down` leaves them; delete them by hand if you want them gone.

**Cost:** three VPN gateways, nine database nodes, five etcd members, three API machines, a Premium container registry and (if on) the fronts and Cloudflare load balancing all bill while they exist. The repository has a `pausing-for-cost` runbook for stopping machines, which saves compute but not disks, gateways or endpoints.

**Not verified, so treat as risks:**

- The commands in Parts 1 and 2 that create state buckets, app registrations, federated credentials and workload identity pools are suggestions in the repository's style. The runbooks give the rules but not every command. A wrong flag shows up as a failed first sign-in, not a damaged account.
- This guide has not been run end to end. The repository's notes disagree on whether the Databricks placeholder secrets (Part 3) are enough for the Databricks layers to make nothing. The newer text says yes.
- The Azure Front Door, the Cloudflare load balancer and the certificate renewal have never run against a live account, according to the runbooks.
- Renewal and rotation can race on the Azure API secret, because neither uses compare-and-set. The next weekly renewal repairs a dropped change.
- Run `scripts/identity_rights_azure.sh` again before applying `identities` with renewal on, or the `Key Vault Certificates Officer` assignment is refused.
- Source documents, in order of use: `docs/runbooks/first-run.md`, `environment-lifecycle.md`, `docs/credentialed-workflows.md`, `infra/envs/README.md`, `rotating-credentials.md`, `applying-the-ledger-schema.md`, `first-entry.md` and `public-name.md`.
