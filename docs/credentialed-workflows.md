# Credentialed workflows

Four workflows hold cloud access: `infra-apply` plans and applies one layer of one environment, `publish-images` copies a pinned container image into the three clouds' private registries, `rotate-credentials` issues and rotates each API machine's certificates and cell credentials, and `lakebase-administrator` writes a Lakebase project's administrator credentials into the cell's cloud secret. Applying by hand, as in [`infrastructure.md`](infrastructure.md), still works. Use one or the other for a layer, never both at once.

## Why this repository needs more care

The repository is public, so **anyone can read a workflow's log and its job summary**. A plan or an apply prints account numbers, subscription and project ids, key addresses and resource names. None of those is a secret, but together they identify your accounts. So these workflows are built to keep them out of the log:

- **Every tofu command's output goes to a log file**, not the job's log (`scripts/quiet.sh`). The files and the readable plan are copied to a **private plan store**, a private S3 bucket, under the run's id (`scripts/keep_logs.sh`).
- **The job summary holds only counts and a fingerprint**: how many resources are added, changed, destroyed and replaced, and a hash of the plan text (`scripts/plan_counts.py`). You read the plan itself from the plan store before you approve an apply.
- **The Azure commands that print a vault's or a registry's settings have their output dropped**, and `publish-images` masks every registry address, account number and project id before anything can print one.
- **The plan's JSON form is never uploaded.** It holds raw sensitive values, so it is read for its counts and left on the runner.

What the workflows cannot promise: the sign-in actions (`azure/login`, `google-github-actions/auth`) write their own log lines. Read the public log of your first run and check it holds nothing you would not publish.

## The guards

| Guard | Where it is enforced |
| --- | --- |
| Started only by dispatch, never by a push, a pull request or `pull_request_target` | The workflows' `on:` |
| Only from `main`, and only by the repository's owner | Each job's `if:` (`github.ref`, `github.actor == github.repository_owner`) |
| A named person approves before an apply, a publish or a rotation | The `infra-apply` and `rotate-credentials` environments' required reviewers |
| Only `main` can use the environments | The environments' deployment branches |
| Each cloud trusts one environment of this repository only | The cloud trust policies below |
| Changes to workflows, scripts and infrastructure need the owner's review | `.github/CODEOWNERS` and the ruleset for `main` |
| Third-party actions are pinned to a full commit | `tests/test_infra_apply_workflow.py` |

Agents never dispatch these workflows and never hold these roles.

## Replacing one machine

`infra-apply` has an optional `replace` input for rolling a new node image (see [Rolling a new node image](runbooks/rolling-the-node-image.md)). It takes the address of **one** machine. That is a `node` or `member` of an instance or virtual machine resource, with its index, such as `module.<name>.aws_instance.node[1]`, or an API machine, which has no index because each cell has one, such as `module.api_aws.aws_instance.api` (use the `api` layer; the Azure and Google Cloud machines are `module.api_azure.azurerm_linux_virtual_machine.api` and `module.api_gcp.google_compute_instance.api`). A pattern, a list, any other resource without an index or anything else is refused before tofu runs (`scripts/replace_guard.py`).

The plan job then refuses a plan that deletes a data disk, deletes anything except the machine and its disk attachment, or replaces any other machine. The one addition is for an API machine on Azure: its role assignments take their principal from the machine's system-assigned identity, so they are replaced with it, and the check accepts exactly that (a role assignment that is deleted and made again, in the machine's own module) and nothing else. The other addition is for the AWS API machine when a load balancer is in front of it (K-23e): the load balancer's attachment of the machine to its target group is built from the machine's id, so it is replaced with it, and the check accepts exactly that one attachment, deleted and made again, and nothing else of the load balancer. The approved fingerprint covers the replacement, and the apply job plans again with the same address and compares. A replacement of that kind is one apply: the disk is detached (on AWS the machine is stopped first), the machine is replaced, and the same disk is attached to the new machine. Replace one machine per run, and check the cell is healthy between runs.

## One-time setup

### 1. GitHub

**Settings, Environments.** Make these environments with exactly these names. `rotate-credentials` has its own section below, because its identities are different.

| Environment | Required reviewers | Deployment branches | Holds |
| --- | --- | --- | --- |
| `infra-plan` | Optional | `main` only | Read-only identities |
| `infra-apply` | **You** (and a second person when you have one, with "Prevent self-review") | `main` only | Applying identities |
| `rotate-credentials` | **You** | `main` only | Identities that sign certificates and write the API secrets, and nothing else |

**Settings, Rules, Rulesets.** A ruleset for `main`: require a pull request, require review from the code owners, block force pushes and deletion.

**Settings, Actions, General.** Require approval for all outside contributors. Set the workflow permissions to read-only. **Settings, Moderation, Interaction limits:** collaborators only.

Each environment gets **secrets** and **variables** (Settings, Environments, the environment), with its own values.

**Anything that identifies your accounts is a secret, not a variable.** GitHub prints a step's environment and an action's inputs in the log header, and anyone can read that log. A secret is masked there as `***`. A variable is printed in full. Masking only hides values in logs. It does not control access: the cloud trust below does that.

| Secret | Value |
| --- | --- |
| `AWS_ROLE_ARN` | The role for this environment. Required, because the plan store is in AWS. |
| `PLAN_STORE` | The private bucket and prefix for logs, such as `s3://<state bucket>/plans`. Required. |
| `TOFU_BACKEND_CONFIG` | The partial backend settings, one `name = "value"` per line, such as `bucket = "..."`, `region = "..."`, `use_lockfile = true`, `encrypt = true` |
| `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` | The app registration for this environment, the tenant and the subscription. Azure is skipped when `AZURE_CLIENT_ID` is empty or unset. |
| `GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_SERVICE_ACCOUNT` | The provider and the service account for this environment. Google Cloud is skipped when the provider is unset. |
| `AZURE_KEY_VAULT_NAME`, `AZURE_KEY_VAULT_RESOURCE_GROUP` | Optional. From the `private-access` layer's outputs. See "The Azure Key Vault and the runs" below. |
| `TF_VAR_<variable name>` | One per sensitive input of the layers. Only secrets with this prefix reach OpenTofu. GitHub shows names in capitals and the workflow lowers the part after the prefix. |

| Variable | Value |
| --- | --- |
| `AWS_REGION` | The region the role is assumed in (the state bucket's region). Already public in `infra/geos.json`. |
| `TOFU_STATE_KEY_NAME` | Optional. `key` (the default) or `prefix` |

A secret set on the repository works too, and an environment's secret of the same name wins. Put them on the environments, so only jobs that run in `infra-plan` or `infra-apply` can read them.

The state path for a layer is added for you: `<env>/<layer>`.

### 2. The plan store

A private S3 bucket (the state bucket will do, under its own prefix). Both AWS roles may `s3:PutObject` on `<bucket>/plans/*` and nothing more there. **You** read it, with your own cloud sign-in, not through GitHub.

### 3. AWS

1. IAM, Identity providers: an OpenID Connect provider with URL `https://token.actions.githubusercontent.com` and audience `sts.amazonaws.com`.
2. Two roles, `infra-plan` and `infra-apply`. Each has this trust policy, with its own environment name in the last line. **Never use a wildcard in the subject.**

```json
{
  "Version": "2012-10-17",
  "Statement": [{
    "Effect": "Allow",
    "Principal": {"Federated": "arn:aws:iam::<account id>:oidc-provider/token.actions.githubusercontent.com"},
    "Action": "sts:AssumeRoleWithWebIdentity",
    "Condition": {"StringEquals": {
      "token.actions.githubusercontent.com:aud": "sts.amazonaws.com",
      "token.actions.githubusercontent.com:sub": "repo:UstDoesTech/OpenLedgerKernel:environment:infra-apply"
    }}
  }]
}
```

The `infra-plan` role's last line ends `:environment:infra-plan`. **Check which subject your repository sends:** `gh api repos/UstDoesTech/OpenLedgerKernel/actions/oidc/customization/sub`. If it says `"use_immutable_subject": true`, use the `sub_claim_prefix` it prints (it carries the owner and repository ids) in place of `repo:UstDoesTech/OpenLedgerKernel`. Otherwise AWS refuses the plain form with "Not authorized to perform sts:AssumeRoleWithWebIdentity".

3. `infra-plan`: `ReadOnlyAccess`, read access to the state bucket and its key, and `PutObject` on the plan store's prefix. It never writes state. `infra-apply`: what the modules need to create networks, VPN, instances, keys and roles, plus read and write on the state bucket. This is a wide role, so what limits it is the approval, the trust condition above and your account's region controls.
4. Maximum session: 4 hours for `infra-apply` (VPN gateways are slow), 1 hour for `infra-plan`.

### 4. Azure

1. Entra ID, App registrations: two, `infra-plan` and `infra-apply`. Do not make a client secret.
2. For each, Federated credentials, "GitHub Actions deploying Azure resources": organisation `UstDoesTech`, repository `OpenLedgerKernel`, entity type **Environment**, name `infra-plan` or `infra-apply`. The subject is `repo:UstDoesTech/OpenLedgerKernel:environment:infra-apply`. If the repository sends the immutable subject, choose "Other issuer" and type the subject by hand, as under AWS. The issuer is `https://token.actions.githubusercontent.com` and the audience `api://AzureADTokenExchange`.
3. Role assignments on the subscription. `infra-plan`: `Reader` and `Storage Blob Data Reader` on the state container, plus `Storage Queue Data Reader` and `Storage Blob Data Reader` on the subscription (the `network` layer reads the flow-log storage account through Microsoft Entra ID, never with an account key, so the plan identity needs no `listKeys`). `infra-apply`: `Contributor`, `User Access Administrator` and `Storage Blob Data Contributor` on the state container, plus `Storage Queue Data Contributor` and `Storage Blob Data Contributor` on the subscription. For `publish-images`, the applying identity also needs `AcrPush` on the registry.

#### The VPN shared key (the `interconnect` layer)

Refreshing the VPN connections makes the provider read each connection's pre-shared key. A plain `Reader` is refused, and Azure answers with a 500 (`retrieving Shared Key for Connection ... InternalServerError`) rather than a 403. Give the `infra-plan` identity this narrow custom role on the resource group that holds the connections (the `infra-apply` identity's `Contributor` already covers it):

```
az role definition create --role-definition '{
  "Name": "VPN shared key reader",
  "Description": "Read VPN connection shared keys so tofu plan can refresh connections",
  "Actions": ["Microsoft.Network/connections/sharedKey/action", "Microsoft.Network/connections/sharedKey/read"],
  "AssignableScopes": ["/subscriptions/<subscription id>/resourceGroups/<resource group>"]}'
az role assignment create --assignee <infra-plan client id> --role "VPN shared key reader" \
  --scope /subscriptions/<subscription id>/resourceGroups/<resource group>
```

This lets the plan identity read the VPN keys, which the apply identity and the `TF_VAR_` secret already hold. The plan job runs only on `main`, only for the owner, in an environment limited to `main`. Role changes take a few minutes. Never paste `az network vpn-connection shared-key show` output anywhere public.

#### The Azure Key Vault and the runs

The Key Vault from `infra/envs/uk/private-access` keeps its firewall on **Deny**. A run adds its own address (one host, `/32`) to the vault's firewall, plans or applies, and a last step that always runs removes it, even after a failure. If the removal fails, the run warns, and you remove the address by hand (`az keyvault network-rule remove`). Give each identity these roles **on the vault only**:

| Identity | Roles on the vault |
| --- | --- |
| `infra-plan` | `Key Vault Contributor`, `Key Vault Reader`, `Key Vault Secrets User` |
| `infra-apply` | `Key Vault Contributor`, `Key Vault Secrets Officer`, `Key Vault Crypto Officer` |

### 5. Google Cloud

1. A workload identity pool and an OpenID Connect provider with the issuer `https://token.actions.githubusercontent.com`, the attribute mapping `google.subject=assertion.sub,attribute.repository=assertion.repository,attribute.environment=assertion.environment` and the attribute condition `assertion.repository == 'UstDoesTech/OpenLedgerKernel' && assertion.environment in ['infra-plan','infra-apply']`.
2. Two service accounts, `infra-plan` (`roles/viewer` and read on the state bucket) and `infra-apply` (what the modules need, and read and write on the state bucket).
3. Let each environment act as its service account only:

```
gcloud iam service-accounts add-iam-policy-binding infra-apply@<project>.iam.gserviceaccount.com \
  --role roles/iam.workloadIdentityUser \
  --member "principalSet://iam.googleapis.com/projects/<project number>/locations/global/workloadIdentityPools/<pool>/attribute.environment/infra-apply"
```

and the same for `infra-plan`.

### 6. Rotating certificates and credentials (`rotate-credentials`)

One central certificate authority signs every cell's certificates (decision D-17). Its key is an AWS KMS signing key made by the `authority` layer, which can sign and cannot be exported. The `rotate-credentials` workflow asks KMS to sign, and writes each cell's certificates and cell credentials into that cell's API secret as a new version. Its identities are separate from `infra-apply`, and each may do only this:

| Cloud | What the `rotate-credentials` identity may do |
| --- | --- |
| AWS | `kms:Sign` and `kms:GetPublicKey` on the authority key. `secretsmanager:GetSecretValue`, `PutSecretValue` and `ListSecretVersionIds` on the authority's certificate secret and on the AWS API secret. Read on the state bucket for the `api` and `authority` layers, and `PutObject` on the plan store's prefix. One more write (K-24bt): `secretsmanager:PutSecretValue` on secrets named `*/databricks-administrator` in the cell's account and region, which the `api` layer makes empty for a Lakebase cell. It is write only, so it cannot read, list or delete that secret. Nothing else. |
| Azure | On the vault only: `Key Vault Secrets Officer`, so it can read and write the Azure API secret, and `Key Vault Contributor`, so the run can open the vault's firewall to its own address and close it again. Nothing else. |
| Google Cloud | `roles/secretmanager.secretVersionAdder`, `roles/secretmanager.secretAccessor` and `roles/secretmanager.viewer` on the Google Cloud API secret only. With a managed Google Cloud cell, `roles/cloudsql.viewer` on that one instance only, by a condition (K-24gb). Nothing else. |

No run reads a database administrator's credential, proving or not (K-19dd, decision D-19). The one new write above is for a Lakebase project's Databricks service principal (decision D-29), which the `lakebase-administrator` workflow puts into the cloud secret from GitHub secrets. That is a write only, and no run reads it. The workflow signs in with this identity and the `rotate-credentials` environment, by a person's decision on 2026-12-08, and so Azure needs no new right: its identity already holds a vault role that writes secrets. Google Cloud has no Lakebase region in the UK. The node agent on each self-hosted primary makes a dedicated application role and writes its connection string into the cell's API secret itself, so these identities hold no right to an administrator's secret.

#### Managed cells (K-24d)

For a cell whose database a cloud runs, the run writes the API secret's `db.conn` with a host, port, role (`ledger_app`, or on Google Cloud the IAM user from the api layer's `database_user`, which the manifest must carry and which is refused if it is not `name@project.iam`) and database (`postgres`) and no password, and `db-sign-in` with the word the service signs in by (`aws_iam`, `azure_entra` or `gcp_iam`). It writes both whenever it writes credentials, and always as the manifest says, so an old `db.conn` that holds a password cannot stop the service. It never reads the managed service's administrator secret: the code that writes `db.conn` has no way to.

- **The manifest.** The builder marks a managed cell from the cells layer's `kind`. It refuses to run a managed cell that has no `db_ca`: the cloud's public CA bundle for its database service. Give each one with `--db-ca <cloud>=<file>` (the file holds a public bundle). A self-hosted cell is unchanged and gets none of these.
- **What reads the word.** The service reads `db-sign-in` through `LEDGER_DB_SIGN_IN_FILE`, which the API boot module sets (K-24e). Boot files reach a machine only when it is replaced, so replace each API machine once, after this is applied.
- **The CA bundle.** The workflow runs `scripts/fetch_database_ca.py` for each managed cell and passes the result with `--db-ca` (K-24f). It downloads the cloud's published bundle over https, checks it holds certificates and nothing else, and removes it at the end of the run. The bundle is public. AWS and Azure are supported. AWS gives the bundle of the cell's own region (read from the database's host name), not the global one, and Azure gives the three roots Microsoft publishes, each checked against its published SHA-1 thumbprint (K-24g). The AWS global bundle has over a hundred certificates and is bigger than the 65,536 bytes Secrets Manager holds in a secret, so the write of the API secret failed with "a secret could not be written". A bundle over 20,000 bytes is refused before it is written. The script can also read a Google Cloud instance's own server CA through the Cloud SQL Admin API, with the run's access token (in a private file, removed at the end) and the project the sign-in step reports (K-24gb). The identity's right to do that is `roles/cloudsql.viewer` on that one instance, a project binding with a condition. The `api` layer makes it, because the `infra-apply` account that applies the identities layer may not set project IAM. The identity does not exist until the identities layer is applied, so apply `authority`, `api` and `identities`, then set the api layer's `rotation_identity_email` (the identities layer's `service_account` output) and apply `api` again. Until then a managed Google Cloud cell stops the run with a refusal from the API.
- **Not yet.** Lakebase is not listed (K-24cb and I-01wfc).

#### How the identities are made (K-19c, decision D-18)

You do not make these identities by hand. The `identities` layer (`infra/envs/uk/identities`) makes them, and you apply it with `infra-apply` like any other layer. The one list of what they may do is [`infra/rotation-identity.json`](../infra/rotation-identity.json). The modules read it, and a test holds this page to it. The identities are:

- AWS: the role `rotate-credentials`, trusted only for the web identity subject `repo:UstDoesTech/OpenLedgerKernel:environment:rotate-credentials` and the audience `sts.amazonaws.com`. A second policy, `ledger-rotate-credentials-boundary`, holds the same document and is the role's permissions boundary.
- Azure: a user-assigned managed identity `rotate-credentials` with a federated credential for the same subject. It is a managed identity and not an app registration, so making it needs no right in Microsoft Entra ID. The workflow signs in with its client id in the same way.
- Google Cloud: the service account `rotate-credentials`, which only the `rotate-credentials` environment can act as, and no role on the project.

The identities may do these things, and nothing else. For AWS the actions are, in full:

| Group | Actions |
| --- | --- |
| Signing | `kms:GetPublicKey`, `kms:Sign` |
| Secrets | `secretsmanager:GetSecretValue`, `secretsmanager:ListSecretVersionIds`, `secretsmanager:PutSecretValue` |
| The AWS cell's secrets' key, if it is not the account's default (`TF_VAR_encryption_arn`). It must be the tenant's key when the API secret or the database machines' certificates use it | `kms:Decrypt`, `kms:GenerateDataKey` |
| The state bucket's key, if it is not the bucket's default (`TF_VAR_state_encryption_arn`) | `kms:Decrypt` on that key only |
| The plan store's key, if it is not the bucket's default (`TF_VAR_plan_store_encryption_arn`) | `kms:GenerateDataKey` on that key only |
| The etcd members' key, which the control-plane layer makes and outputs as `aws_kms_key_arn` (never set by hand) | `kms:Decrypt`, `kms:GenerateDataKey` on that key only |
| State | `s3:GetObject` on the `api`, `authority`, `cells` and (when the environment has a control plane) `control-plane` state objects only, and `s3:ListBucket` on the state bucket |
| Database machines' certificates | `secretsmanager:PutSecretValue` on each of the AWS cell's database machines' secrets only |
| The etcd members' certificates | `secretsmanager:PutSecretValue` on each of the control plane's AWS etcd members' secrets only |
| Logs | `s3:PutObject` on the plan store's prefix only |

For Azure the roles are `Key Vault Contributor` and `Key Vault Secrets Officer`, on the API vault only (Secrets Officer also writes the database machines' and the etcd members' certificates, which are in the same vault). For Google Cloud they are `roles/cloudsql.viewer` on a managed cell's one instance only, `roles/secretmanager.secretAccessor`, `roles/secretmanager.secretVersionAdder` and `roles/secretmanager.viewer` on the API secret only, `roles/secretmanager.secretVersionAdder` on each of the Google Cloud cell's database machines' secrets only and on each of the control plane's Google Cloud etcd members' secrets only. Tests over the OpenTofu fail if a policy grants an action that is not in the list, grants an action on every resource, gives a role on a subscription or project, or lets an identity change any identity or permission.

#### The certificate renewal identity (S-16c)

The `renew-certificate` workflow signs in as its own identity (decision D-31). It holds the same two vault roles as the rotation identity and one more, `Key Vault Certificates Officer`, on the same vault, so it can import the renewed certificate as a Key Vault certificate. Azure Front Door reads certificates, not secrets, so the workflow imports a PFX with no password and each renewal becomes a new version of the certificate. The rotation identity does not hold the certificate role. When the variable `API_SECRET_NAME` is set, it also keeps the public chain and key in the Azure API secret as `public.crt` and `public.key` (S-16e), using the identity's existing right to write secrets in the vault. It writes back every other file as it found it. The workflow prints counts only: the certificate, its key and what `az` says stay in a private directory that is removed at the end.

The `infra-apply` identity may hand out `Key Vault Certificates Officer` only after `scripts/identity_rights_azure.sh` runs again, because the custom role lists the roles it may assign. Run it once, in your own session, before you apply the `identities` layer with certificate renewal on.

#### What the infra-apply identities need to make them

Making an identity is itself a right, so it is kept as small as it can be and bounded. It is in [`infra/applier-rights.json`](../infra/applier-rights.json), and one script for each cloud gives it, once, in your own session (each prints what it would do until you add `--apply`):

| Cloud | The extra rights of the `infra-apply` identity | The bound |
| --- | --- | --- |
| AWS | `iam:CreateRole`, `iam:UpdateRole`, `iam:UpdateAssumeRolePolicy`, `iam:PutRolePolicy`, `iam:PutRolePermissionsBoundary` and the matching read, delete and tag actions on the one role `rotate-credentials`. `iam:CreatePolicy`, `iam:CreatePolicyVersion` and the matching read, delete and tag actions on the one policy `ledger-rotate-credentials-boundary`. `iam:GetOpenIDConnectProvider` on the GitHub provider. Run `scripts/identity_rights_aws.sh`. | Named resources only. An explicit deny of `iam:DeleteRolePermissionsBoundary`, `iam:AttachRolePolicy` and `iam:DetachRolePolicy`. It can change this role and its boundary, so read the plan of the `identities` layer. It cannot touch any other role. |
| Azure | The custom role `Ledger rotation identity manager`: managed identities, their federated credentials, resource groups and role assignments. Run `scripts/identity_rights_azure.sh`, then remove `User Access Administrator` from the identity. | The custom role replaces `User Access Administrator`, which was wider. Narrowing which roles it may hand out, with a condition, is a follow-up. |
| Google Cloud | The custom role `ledgerRotationIdentityManager`: create, update, delete and set the policy on service accounts, and set the policy on secrets. Run `scripts/identity_rights_gcp.sh`. | Bound with a condition to service accounts whose name starts with `rotate-credentials@` and to secrets, with a deny of project, folder and organisation policy changes. |

After `infra-apply` makes the layer, its output `environment_secrets` gives four identifiers. A person enters them in GitHub, because OpenTofu has no GitHub token and should not. They are not credentials. The values are `AWS_ROLE_ARN`, `AZURE_CLIENT_ID`, `AZURE_TENANT_ID` and `GCP_SERVICE_ACCOUNT`.

Two steps stay by hand, because nothing in OpenTofu can do them safely:

1. GitHub: the `rotate-credentials` environment, limited to `main`, with you as the required reviewer. Enter the four identifiers above, and `PLAN_STORE`, `TOFU_BACKEND_CONFIG`, `AZURE_SUBSCRIPTION_ID` and `GCP_WORKLOAD_IDENTITY_PROVIDER`, exactly as in step 1. Also set `AZURE_KEY_VAULT_NAME` and `AZURE_KEY_VAULT_RESOURCE_GROUP` (the `private-access` layer's outputs). Without them the run never opens the vault's firewall, and reading the Azure secret fails with `az, blocked by a firewall`. The run warns when `AZURE_CLIENT_ID` is set and the vault name is not.
2. Google Cloud: widen the provider's attribute condition to `assertion.repository == 'UstDoesTech/OpenLedgerKernel' && assertion.environment in ['infra-plan','infra-apply','rotate-credentials']`. The provider is made by hand, as in step 5.

Then apply the `authority` layer, the `api` layer and the `identities` layer with `infra-apply`, in that order. The layer's inputs are `TF_VAR_` secrets like the other layers': `TF_VAR_azure_subscription_id`, `TF_VAR_state_bucket`, `TF_VAR_plan_store` and `TF_VAR_workload_identity_pool`. The first rotation makes the authority's certificate and keeps it in the layer's secret. The runbook is [Rotating certificates and credentials](runbooks/rotating-credentials.md).

### 7. The application role of a managed cell (`ledger-pki managed-role`, K-24ca)

A managed cell's API signs in as its machine's identity, so its database needs one role that belongs to that identity and holds only the ledger's schema. `ledger-pki managed-role` makes it. A person runs it once for each managed cell and approves it. It is not part of `rotate-credentials`, and `rotate-credentials` never reads the managed service's administrator secret. Because a managed database has a private address, a hosted runner cannot run it. It runs from the cell's API machine, as a one-off unit that a person switches on for one apply (K-24cc, `docs/runbooks/applying-the-ledger-schema.md`), or by hand from any host that can reach the database.

- **What it needs.** A file holding the administrator's connection string for that one cell, and the cloud (`--cloud aws`, `azure` or `gcp`). It signs in as the administrator, runs its statements (ten on AWS, eight on Azure and Google Cloud) and stops. On Azure and Google Cloud the administrator has no password, so the file's password is a short-lived access token for that administrator, which you make for the run and delete after. Nothing in the command writes a secret, so the administrator's credential cannot reach anything the API reads. The file is the person's to make and delete.
- **What it makes.** The role `ledger_app` with no password, no superuser, no right to make roles or databases, tied to the cloud's identity: on AWS, membership of `rds_iam`; on Azure, a role Entra makes for the one object id of the machine's managed identity (`--object-id`, the `object_id` of the api layer's `database_principal` output), as a service; on Google Cloud, the IAM database user the infrastructure made for the machine's service account (`--role`, the api layer's `database_user` output), which this step finds and limits and never makes. It owns the `ledger` schema and nothing else, and its search path is that schema. `ledger-api migrate` then runs as this role.
- **Running it again** changes nothing, and puts right a password or a power that has crept in. PostgreSQL lets a role change its own password, so the database cannot forbid that. On RDS, `rds_iam` membership makes the service refuse password sign-in for the role.
- **What it prints.** One line of counts, `managed role: statements run: 10, failed: 0`. A failure names the step, never the database's own words, a host, a role or a token.
- **What is not built yet.** The workflow that runs it with the administrator's secret and an approval, and a boot unit that makes the administrator's token on Azure and Google Cloud. Until then a person runs the command by hand for those two. Lakebase is made by `ledger-api managed-role` (K-24bj). The Azure step is proved against a stand-in for Entra's function and the Google Cloud step against a pre-made role, so the first run on a real Azure or Google Cloud server is the first proof of those two ties.

### 8. Carrying a Lakebase administrator's credentials (`lakebase-administrator`, K-24bs)

A Lakebase cell's one-off role step signs in as the project's administrator, a Databricks service principal apart from the API's (decision D-29). The step reads two files from a cloud secret that the `api` layer made empty. This workflow fills that secret from the environment's GitHub secrets, so nothing is copied by hand. It is `workflow_dispatch` only, runs from `main` for the repository's owner, and waits for a person to approve the `rotate-credentials` environment. It shares that environment, and so signs in as the rotation identity, by a person's decision on 2026-12-08. That identity may write the administrator's secret and may not read it (K-24bt). An agent never dispatches it.

Put these as **secrets** of the `rotate-credentials` environment. They are credentials or they identify the project, so none is a variable:

| Secret | Value |
| --- | --- |
| `LAKEBASE_ADMIN_WORKSPACE` | The Databricks workspace address, `https://` and no path. |
| `LAKEBASE_ADMIN_CLIENT_ID` | The administrator service principal's application id, in lower case. |
| `LAKEBASE_ADMIN_CLIENT_SECRET` | Its client secret, made with the all-APIs scope at the Read and Write level. Leave it out to sign in by federation instead. |
| `LAKEBASE_ADMIN_FEDERATION_IDENTITY`, `LAKEBASE_ADMIN_FEDERATION_AUDIENCE` | Only without a client secret: the machine identity word and the federation audience. |
| `LAKEBASE_ADMIN_ENDPOINT` | `projects/<project>/branches/<branch>/endpoints/<endpoint>`. |
| `LAKEBASE_ADMIN_CONN` | One connection line with no password: `host=... port=5432 user=<the application id> dbname=databricks_postgres sslmode=require`. |
| `LAKEBASE_ADMIN_AWS_SECRET` | The AWS secret to write: `<machine name>/databricks-administrator`, or its ARN. Needed for `cloud` set to `aws`. |
| `LAKEBASE_ADMIN_AZURE_SECRET` | The Key Vault secret to write: `<machine name>-databricks-administrator`. Needed for `cloud` set to `azure`. The vault settings are the rotation's own. |

What it does: a reviewed script (`scripts/lakebase_administrator_files.py`) builds the two files on the runner from those secrets, before any cloud sign-in, and refuses a workspace that is not `https`, an id that is not a lower-case application id, an endpoint of the wrong shape, a connection line that holds a password or does not name the administrator's id as its user, and a missing entry. Then the cloud's own tool writes both as one new version of the secret. The run prints one line of counts, the cloud tool's output goes to a log file kept in the plan store, and the file on the runner is removed even after a failure. It reads nothing back.

Run it with the `api` layer applied and `create_database_role` on, which makes the empty secret, and before the API machine is replaced. To rotate the administrator's client secret, make a new one in Databricks, update the GitHub secret, then run it again. No run reads the administrator's secret.

## The certificate renewal workflow (I-06c)

`renew-certificate` issues and renews the public certificate for the Azure front (decision D-31) and writes it to the Key Vault secret the front reads. It is the **only exception** to "started only by dispatch": it also runs on a schedule, once a week, so the certificate renews with nobody there. The owner chose that in D-31. Everything else in the guards holds: it never runs from a push or a pull request, a dispatch is the owner's only, it runs from `main`, and agents never dispatch it. Its environment, `renew-certificate`, must have no required reviewers, or the scheduled run waits for an approval that nobody gives.

What it holds, and where:

| Secret or variable | What it is |
| --- | --- |
| `CLOUDFLARE_DNS_TOKEN` (secret) | A Cloudflare token that may edit DNS records in the one zone, and nothing else. It is not the `infra-apply` token and the two are never in the same workflow. Held only here. |
| `PUBLIC_NAME`, `ACME_EMAIL` (secrets) | The name the certificate is for, and the contact address the authority keeps. |
| `AZURE_CLIENT_ID`, `AZURE_TENANT_ID` (secrets) | The renewal identity's, from the `identities` layer's `renew_certificate_secrets` output. It trusts only this environment and has the two vault roles the rotation identity has. |
| `AZURE_SUBSCRIPTION_ID`, `AZURE_KEY_VAULT_NAME`, `AZURE_KEY_VAULT_RESOURCE_GROUP` (secrets) | The ones `rotate-credentials` already holds. |
| `CERTIFICATE_SECRET_NAME` (variable) | The name of the vault secret, from the `api` layer's `front_azure` output. A name, not an account identifier. |
| `CERTIFICATE_MODE` (variable) | Unset or `check` proves the path against the authority's staging service and writes nothing. `renew` asks the production service and writes the secret. A person sets it to `renew` only after seeing a check pass. |

The tool prints one line of counts. The certificate, its key, the name, the vault and the token stay in a private directory on the runner, removed at the end, even on failure. No cloud secret is stored in GitHub: Azure trusts the identity token for the environment. The certificate tools are installed from a requirements file pinned by version and by file hash, with the runner's own Python 3.12, and no third-party action beyond checkout and the Azure sign-in is used.

## The Cloudflare token (I-04)

The `public-name` layer makes one public name for the API at Cloudflare (decision D-30). Only that layer gets a Cloudflare credential, an API token, and `scripts/cloudflare_credential.py` gives it to the layer named exactly `public-name` and to no other. The token is the secret `CLOUDFLARE_API_TOKEN`, set on the `infra-apply` environment. It is read only by the plan, replan and apply steps of `infra-apply` and by the up and down loops of `infra-environment`, and each runs `tofu` through the script. Without the secret the layer gets nothing, and it makes nothing unless a person has also set a name.

| Secret | What it is |
| --- | --- |
| `CLOUDFLARE_API_TOKEN` | An API token limited to this account and this zone. Give it only what it needs to make a load balancer, its monitor and its pools. Check the permission names on Cloudflare's token screen. |
| `TF_VAR_public_name` | The public name as a full host name inside the zone. Empty means no name. |
| `TF_VAR_cloudflare_account_id`, `TF_VAR_cloudflare_zone_id` | The ids of the account and the zone. They name things and are not credentials. |
| `TF_VAR_additional_targets` | Optional. A JSON map of a cell's name to the host name its API answers on, for a cell whose public address no layer makes yet. The AWS cell's load balancer is read from the `api` layer. |

Cloudflare's load balancing must be turned on for the account first. It is a paid feature, so the name costs money for as long as it exists. The token is never a variable, a value in a layer, an output or a log line. Rotate it at least every ninety days and whenever someone who could read the environment's secrets leaves: make a new token, set it, run a plan, then delete the old one. The runbook is [Putting one public name in front of the cells](runbooks/public-name.md).

## The Databricks account-level credential

The workspace layers make Databricks workspaces, so their provider needs an account-level credential. Only six layers get one: `workspace-aws`, `workspace-azure`, `lakebase-aws`, `lakebase-azure`, `lakebase-access-aws` and `lakebase-access-azure`, and each gets the credential of its own cloud only. The first makes the workspace, the second makes the Lakebase project inside it, and the third makes the principal and its permission after the API machine exists. If none of a cloud's three secrets is set, those layers get nothing and make nothing, which is right for an environment whose cell in that cloud is not Lakebase. A layer with only some of them set fails before `tofu` runs. `scripts/databricks_credential.py` runs `tofu plan` and `tofu apply` for those layers with the credential of the layer's own cloud in their environment, and nowhere else. It writes no file and prints nothing. Any other layer gets nothing, even when the secrets exist. `infra-apply` and the two loops of `infra-environment` (Up and Down, S-09) read it, and nowhere else. In `infra-environment` the six secrets are named, one by one, on the two steps that work through the layers; each plan, apply and destroy goes through the script with the layer's name, and `init` and `show` run without it. So one approval at the start of Up carries the workspace layers along with the rest.

There are two accounts, one for each cloud (D-26). Set these secrets on the environment that holds the principal:

| Secret | What it is |
| --- | --- |
| `DATABRICKS_AWS_HOST`, `DATABRICKS_AZURE_HOST` | The account console address, starting `https://`. |
| `DATABRICKS_AWS_CLIENT_ID`, `DATABRICKS_AZURE_CLIENT_ID` | The application id of an account-level service principal. |
| `DATABRICKS_AWS_OAUTH_SECRET`, `DATABRICKS_AZURE_OAUTH_SECRET` | Optional. Leave it out to sign in by workload identity federation instead. |

The two environments hold different principals. `infra-apply` holds the one that can make workspaces, keys and principals, and it is behind the approval. `infra-plan` holds a read-only one (an account viewer), so that a plan can refresh state but never change anything. Neither is ever a variable, a value in a layer, or in a log. The account id and the owner's email address are OpenTofu inputs, the first a variable and the second a `TF_VAR_` secret (D-26).

**What it may do.** Create and delete workspaces, their storage and network configurations, keys and private access settings in its own account, and create service principals with their grants and federation policies. It cannot see other accounts and it has no cloud credentials.

**Federation first.** Prefer no secret: make a federation policy on the principal that trusts this repository's `infra-apply` environment, with the same subject as in the cloud trust sections above, and leave the client secret out. The run then signs in with its own GitHub token.

**How to rotate it.** If you use a client secret, make a new one for the same principal in the account console, set it on the environment, run a plan, then delete the old one. Do it at least every ninety days and whenever someone who could read the environment's secrets leaves. If you suspect a leak, delete the principal's secrets first, then rotate.

## Running it

**Actions, `infra-apply`, Run workflow**, on `main`. Start with `plan` on the first layer. The summary shows the counts and a fingerprint. **Read the plan** in the plan store:

```
aws s3 cp s3://<plan store>/<run id>/plan/plan.txt -
```

Then run it again with `apply`: it plans a second time, you approve the environment, and it applies only if the new plan has the same fingerprint. Follow the layer order in [`infrastructure.md`](infrastructure.md). Do not cancel a run part-way: VPN gateways take a long time, and Azure's the longest.

If it says "the plan changed since it was shown", nothing was applied. Read why, then run it again. If a step fails, its output is not in the log. Read the step's log file from the plan store (`aws s3 cp s3://<plan store>/<run id>/plan/ - --recursive`, or `.../apply/`).

### Standing up a whole environment (`infra-environment`)

`infra-environment` runs every layer of an environment in the order of `infra/envs/<env>/lifecycle.json`, so that a new environment is one dispatch and not ten. It is `infra-apply` for each layer in turn, with the same guards: dispatch from `main` by the owner only, all tofu output in the private plan store, and a log and summary that hold layer names and counts only.

1. Run it with `action` set to `list`. The summary shows the layers and steps in order. It needs no approval and holds no secret.
2. Run it with `up`. It shows the same list, then waits for you to approve the `infra-apply` environment. You approve the list **once**, not each layer. A plan for the whole environment cannot be shown first, because later layers read the state of earlier ones.
3. For each layer it plans. It skips a layer with nothing to change. It applies the saved plan otherwise. It **stops** at a plan that destroys or replaces anything (use `infra-apply` for that layer and read the plan), and at the first failure.
4. It stops at an image that is not in the registry yet, and says which. Run `publish-images` for it, then run `infra-environment` again. If the digest in `infra/images.json` is new, merge the pull request that adds it first. It checks the AWS registry only, as a sign that `publish-images` has run.
5. To carry on after any stop, run it again. Layers that are finished have nothing to change.

### Tearing a disposable environment down (`infra-environment`, `down`)

Run it with `action` set to `down` and the environment's name typed again in `confirm`. It works only if `infra/envs/<env>/lifecycle.json` marks the environment `disposable`, and it waits for the approval of `infra-apply`. `list` with `down` shows the layers in reverse order first.

For each layer, last first, it plans and refuses to go on if the layer's state no longer matches its code (it says to run `up` first, which brings the protections into line, because a protection that is still on would stop the destroy half way). It then plans a destroy, refuses it if that would add, change or replace anything, and applies the saved destroy plan. A layer with nothing left is skipped, so after any stop you run it again to carry on. It destroys real resources, so only a person dispatches it and no agent ever does.

When `down` finishes, a read-only job (`leftovers`, the `infra-plan` environment, so the plan identity that cannot change anything) lists what each cloud still holds under the tag `ledger_environment=<env>`. Every layer puts that tag on what it makes: an AWS default tag, a Google Cloud default label, and a tag on the two Azure resource groups. The job prints counts only, fails if anything is left, and keeps the listings, which hold addresses, in the plan store. Two things are expected to remain and are counted apart: AWS keys that are waiting out their 7 days, and Google Cloud key rings and keys, which Google never deletes. For Google Cloud it needs the Cloud Asset API on in the project, and the `infra-plan` service account to be allowed to search assets (`roles/cloudasset.viewer`, if `roles/viewer` is not enough). Its index can lag by a few minutes. A cloud that has no identity set on the environment is reported as not checked.

An environment whose `lifecycle.json` says `destroy_only` is a frozen copy kept only to be torn down: `up` is refused for it, and `down` works as above, with one difference. A frozen copy has no `up` to bring a layer into line, so when a layer's plan only changes things in place (tags, policies, protections), `down` applies that saved plan first and says so in the summary. If the plan adds something, because it was deleted outside OpenTofu, nothing is applied and `down` goes straight to the destroy plan, which still has to be deletes only. A plan that would replace or delete something still stops it. The one now is `europe` (see [Tearing down the old Europe estate](runbooks/tearing-down-europe.md)).

Do not run `infra-apply` on the same environment while this runs: they share state. One job may run for six hours at most, and the AWS session lasts four, so a very slow environment may need a second run. The first layers finished are skipped.

`publish-images` copies one image (`etcd`, `postgres` or `api`) from `infra/images.json` to the three registries by digest, and fails unless each registry gives back exactly that digest. Publish `postgres` after the `cell-first` layer and `etcd` after the `registries` layer.

With the image `flatcar` it copies nothing into a cloud. A separate job, `flatcar-release`, downloads the three files of the pinned Flatcar release, checks each against the `sha256` pinned in `infra/images.json`, and keeps them as assets of the GitHub Release `flatcar-<version>`. It needs the `infra-apply` environment's approval, but it uses none of the cloud identities: its only right is `contents: write` on this repository, to make that release. It never replaces an asset. See [Pinning a Flatcar release](runbooks/pinning-flatcar.md). The Azure and Google Cloud imports that read the release are described below.

With the image `flatcar-aws` (I-01sb) a third job, `flatcar-aws-image`, imports the AWS file into the AWS account. It signs in to AWS only, as the `infra-apply` role, and reads the bucket's name from the `registries` layer's `flatcar_import` output (it never runs `tofu apply`). It takes the file from the release, checks its sha256 against the pin, puts the uncompressed disk in the `registries` layer's import bucket, has EC2 import it as a snapshot and registers an AMI named `ledger-flatcar-<channel>-<version>`, tagged with the file's sha256. If the AMI is there already, it checks that tag and stops. It never replaces an AMI. The disk file is removed from the bucket at the end, and the bucket expires anything left after 7 days. Apply the `registries` layer first, then run it, then apply the layers that start AWS machines (`control-plane`, `api`, `cells`): they look the AMI up by its name and owner `self`, and their plan stops with an AWS error if it is missing.

What the import needs, which a person grants and no agent applies:

| Where | Right | Why |
| --- | --- | --- |
| `registries` layer, made by OpenTofu | The bucket `ledger-<geo>-flatcar-import-<account>` in the geo's AWS region: all public access blocked, owner-enforced, AES256 encryption, TLS only, objects expire after 7 days | Holds the disk file for EC2 to read |
| `registries` layer, made by OpenTofu | The service role `vmimport`, trusted only by `vmie.amazonaws.com` with the external id `vmimport`, allowed `s3:GetObject`, `s3:ListBucket` and `s3:GetBucketLocation` on that one bucket, and `ec2:ModifySnapshotAttribute`, `ec2:CopySnapshot`, `ec2:RegisterImage` and `ec2:Describe*` | EC2 VM Import must assume a role of exactly this name |
| `infra-apply` AWS role (it already holds these through its wide role; list them if you narrow it) | `s3:PutObject`, `s3:GetObject`, `s3:DeleteObject` and `s3:ListBucket` on the import bucket; `ec2:ImportSnapshot`, `ec2:DescribeImportSnapshotTasks`, `ec2:DescribeSnapshots`, `ec2:RegisterImage`, `ec2:DescribeImages` and `ec2:CreateTags`| Puts the file there, starts the import and registers the AMI |
| `infra-plan` AWS role | `ec2:DescribeImages` (its `ReadOnlyAccess` has it) | The layers' AMI lookup |

The snapshot is not encrypted, because it holds a public operating system image. Each machine's own root disk is encrypted with the tenant's key when it is made from the AMI. The AMI and its snapshot are not in any layer's state and carry no `ledger_environment` tag, so `down` leaves them. They hold one copy of the image for the account. Deregister the AMI and delete its snapshot by hand if you want them gone.

With the image `flatcar-azure` (I-01sc) a fourth job, `flatcar-azure-image`, does the same for Azure. It signs in to Azure only, as the `infra-apply` identity. It never runs `tofu apply` and reads no state, so it needs no AWS sign-in: it works out the storage account's name the way the `registries` layer does (`lgflatcar` and the first ten hex digits of the sha256 of the subscription id), and stops unless that account is tagged as the import account, refuses anonymous reads and shared keys, and insists on TLS 1.2, and unless the resource group is in a UK region. It takes the VHD from the release, checks its sha256 against the pin, uploads it as a page blob with Microsoft Entra sign-in, makes a read-only link to it that lasts three hours (masked in the log), makes a temporary managed disk from the link, and makes the managed image `ledger-flatcar-<channel>-<version>` from the disk, tagged with the file's sha256. If the image is there already, it checks that tag and stops. It never replaces an image. At the end, whatever happened, it deletes the temporary disk and the blob. Apply the `registries` layer first, then run it, then apply the layers that start Azure machines (`control-plane`, `api` and `cells`): they look the image up by name in the resource group `ledger-<geo>-images`, and their plan stops with an Azure "not found" error if it is missing. They no longer take the `azure_flatcar_image_id` secret.

What the Azure import needs, which a person grants and no agent applies:

| Where | Right | Why |
| --- | --- | --- |
| `registries` layer, made by OpenTofu | The resource group `ledger-<geo>-images` in the geo's UK region | Holds the managed image. A disposable environment may delete it with the image; any other keeps the protection |
| `registries` layer, made by OpenTofu | A storage account `lgflatcar<10 hex>` (locally redundant): no anonymous reads, no account keys, Microsoft Entra sign-in only, HTTPS and TLS 1.2 or later, infrastructure encryption on, and one private container `flatcar` | Holds the VHD while Azure reads it |
| `infra-apply` Azure identity (it already holds these through its wide role; list them if you narrow it) | `Storage Blob Data Contributor` on that storage account (it covers upload, delete and the user delegation key for the read-only link); on the resource group, `Microsoft.Compute/disks/read`, `write`, `delete` and `Microsoft.Compute/images/read`, `write`, `Microsoft.Storage/storageAccounts/read` | Uploads the file, makes the disk and the image, and cleans up |
| `infra-plan` Azure identity | `Microsoft.Compute/images/read` (its `Reader` role has it) | The layers' image lookup |

The image is generation 1, which every machine size the layers use runs. The registries layer's apply needs the `azure_subscription_id` secret like the other Azure layers. The managed image is not in any layer's state, and it sits in the resource group the layer owns, so a throw-away environment's `down` removes it and the next `up` imports it again (a few minutes). In any other environment the group is protected and `down` stops until you delete the image by hand.

With the image `flatcar-gcp` (I-01sd) a fifth job, `flatcar-gcp-image`, does the same for Google Cloud. It signs in to Google Cloud only, as the `infra-apply` service account. It never runs `tofu apply` and reads no state, so it needs no AWS sign-in: it takes the project from the sign-in and works out the bucket's name the way the `registries` layer does (`ledger-<geo>-flatcar-import-<project id>`). It stops unless that bucket carries the import label, uses uniform access, prevents public access and is in the UK region. It takes the file from the release, checks its sha256 against the pin, puts it in the bucket as it is (Compute Engine reads the gzipped tar), and makes the Compute Engine image `ledger-flatcar-<channel>-<version with dashes>` from it, stored in the UK region, with the features the machines' vTPM needs. The image's description holds the file's sha256. If the image is there already, it checks that and stops. It never replaces an image. At the end, whatever happened, it deletes the file from the bucket, and the bucket expires anything left after 7 days. Apply the `registries` layer first, then run it, then apply the layers that start Google Cloud machines: they look the image up by its name in their own project, and their plan stops with a Google "not found" error if it is missing.

What the Google Cloud import needs, which a person grants and no agent applies:

| Where | Right | Why |
| --- | --- | --- |
| `registries` layer, made by OpenTofu | The bucket `ledger-<geo>-flatcar-import-<project id>` in the geo's UK region: uniform access, public access prevention enforced, Google-managed encryption (always on), no soft delete, objects expire after 7 days | Holds the disk file while Compute Engine reads it |
| `infra-apply` Google Cloud service account (it already holds these through its wide role; list them if you narrow it) | On that bucket, `storage.objects.create`, `get` and `delete` (the role Storage Object Admin on the bucket covers them), and `storage.buckets.get`; on the project, `compute.images.create`, `compute.images.get` and `compute.images.list`, and `compute.images.setLabels` | Puts the file there, makes the image and cleans up |
| `infra-plan` Google Cloud service account | `compute.images.get` and `compute.images.useReadOnly` (its Viewer role has them) | The layers' image lookup |

The image carries the labels `flatcar_version` and `managed_by`. It is in no layer's state, so `down` leaves it and the bucket's apply does not delete it. Delete the image by hand if you want it gone.

`infra-environment` (Up) checks the Flatcar images for you (I-01se). Its sequence has four steps after the `registries` layer and before `control-plane`: `publish-flatcar`, `import-flatcar-aws`, `import-flatcar-azure` and `import-flatcar-gcp`. Each names a `publish-images` input. Up does not run them, as it does not run the etcd step: it checks that the result is there, and if it is not it stops with `The <image> image is not there yet. Run the publish-images workflow with image=<image>, then run this workflow again.` Up checks the kept release for `flatcar`, the AMI for `flatcar-aws`, the managed image for `flatcar-azure` and the Compute Engine image for `flatcar-gcp`, and in each case that it was made from the file pinned in `infra/images.json`. A first run therefore stops at `flatcar`, and you run the four in that order, with a run of Up in between or at the end: it carries on from where it stopped. Up needs `contents: read` on this repository for the release check, which it already has.

`rotate-credentials` is run by a person, on `main`, and waits for the approval of its environment. It prints one line of counts and nothing else, so you read nothing from its log except whether it worked. See [Rotating certificates and credentials](runbooks/rotating-credentials.md).

## Revoking access

- **Stop everything now:** delete the `infra-apply` environment, or remove its reviewers and secrets. Without it the job cannot get a token.
- **Cloud side:** delete the AWS role's trust, the Azure federated credential, or the Google provider's binding. Each is independent of GitHub and works at once.
- **Rotate** the `TF_VAR_` secrets on your own schedule. The other secrets name your accounts and are not credentials, so there is nothing to rotate, but change them if you rebuild an account. The workflows store no cloud credential.
