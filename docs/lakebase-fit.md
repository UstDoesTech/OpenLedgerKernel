# Lakebase fit

What the kernel needs from Postgres, set against what Databricks Lakebase offers. Written as a plan, before any change. Nothing here has been applied, and no Databricks workspace has been touched.

Read the dates: product pages change. Each claim names the page it came from. A person should check the three risky rows (commit, roles and regions) against a real project before a Lakebase cell is relied on.

## What the kernel needs

| Need | Lakebase | Verdict |
| --- | --- | --- |
| Plain Postgres: no extensions, no logical replication slots | Postgres 16, 17 and 18 are offered (Azure page). The module pins 16. | Fits |
| A commit that survives the loss of a compute | Storage is separate from compute. A commit is durable once enough storage nodes hold the log, so a lost compute loses no committed write. | Fits. Prove it (row below) |
| Standbys in other zones | High availability adds secondary computes in other zones. It does not add copies of the data. | Fits, with a different meaning from "synchronous standby" |
| Always up | Scale to zero must be off. The module sets autosuspend off. | Fits, set by the module |
| Sign in with no stored password (D-24) | OAuth tokens for a service principal. On AWS a machine's IAM role can be exchanged for a Databricks token, so no client secret is kept (federation). | Fits on AWS. Unproven on Azure |
| A role that owns only the ledger's schema | Roles are made through a Databricks function, not plain `CREATE ROLE`. | Fits. The step is built and was checked on a real project (K-24bj) |
| Private network and our own key | Private Link and the customer-managed key belong to the workspace. | Cannot be checked from the project (as now) |
| UK or Europe data stays there | Offered only in some regions (below). | Constrains where (D-25, decided) |
| Long connections | Connections end after a fixed life and when a compute fails over. | The kernel must reconnect (K-24bk) |

## Regions

Read from the Databricks and Microsoft pages listed below. A blank in a Databricks table means not offered.

| Geography | Cloud and region in `infra/geos.json` | Lakebase offered |
| --- | --- | --- |
| UK | AWS eu-west-2 | Yes |
| UK | Azure uksouth | Yes |
| UK | Google Cloud europe-west2 | No |
| Europe | AWS eu-north-1 | No (AWS offers eu-west-1, eu-west-2 and eu-west-3) |
| Europe | Azure northeurope | Yes |
| Europe | Google Cloud europe-north1 | No (Google Cloud lists europe-west3 and some others) |

The AWS cell that now runs (eu-north-1) therefore cannot move its database to Lakebase in place. A Lakebase cell is a new cell. D-25 decided it: the AWS cell moves to London.

## Risks and how each is handled

1. **Commit durability is stated, but the README note is stale.** `infra/README.md` said Lakebase's commit behaviour was not documented. The Databricks pages describe the log being held by a majority of storage nodes before a commit returns. Prove it with a failover test against a real project, not from the page alone.
2. **Role creation differs.** A Lakebase role comes from a Databricks function in an extension. The administrator role must be able to call it. K-24bj built the step, and on 2026-12-08 a person confirmed on a real project that the administrator can call it. What the run showed, and the gaps it found, are in `docs/infrastructure.md`. The steps are in [Proving a Lakebase cell on a real project, by hand](runbooks/proving-lakebase.md).
3. **Sign-in secret.** The API's `lakebase_oauth` source reads a client secret from a file. AWS federation would remove the file. K-24bd decides this per cloud and keeps the secret out of any output.
4. **Connection life and failover.** The kernel must open a fresh connection with a fresh token and must not retry a write that may have happened unless it is idempotent. K-24bk.
5. **Workspace settings.** Private Link and the key are set once per workspace by a person. The module keeps refusing a Lakebase cell until the caller states both.
6. **Postgres version.** Pinned to 16 in the module. Self-hosted and managed cells use 16 too. Do not move one form alone.

## Decisions made on 2026-12-03

- **D-25 (decided).** The proving deployment moves to the UK geography. AWS runs in London (eu-west-2) and Azure in UK South. Google Cloud stays in London, where Lakebase is not offered, so that cell is self-hosted or managed.
- **D-26 (open).** This repository's OpenTofu makes each Lakebase cell's workspace, its networking and its principals. The proposal is in `plan/tasks.yaml`. Issue "Decision needed: D-26" asks for approval.
- **The goal.** Each cell runs as self-hosted, managed or Lakebase, in any mixture, wherever the cloud and region offer it (I-01wf).

## What the API machine needs for Lakebase

The machine signs in as a service principal that exists inside a Databricks workspace. So the infrastructure has to make, in order:

1. The workspace, with Private Link and a customer-managed key (I-01wc on AWS, I-01wd on Azure).
2. The network paths from the API tier to the workspace, default-deny (I-01wb on AWS, I-01wd on Azure).
3. The service principal, its federation policy and its permission on one project (I-01we).
4. The Postgres role it signs in as, with the ledger's schema only (K-24bj).
5. The credential that lets the workflow do steps 1 and 3 (S-08), and the person's approval for it.

## The scope of the sign-in

The API's sign-in file may hold a `scope`: the text sent as the scope of the token request, such as `all-apis`. Without it the request asks for `all-apis`. Databricks does not issue a token wider than the client secret, so a secret made with a narrow scope needs the same scope in the file. A value that is not plain text (letters, digits, spaces and `-_.:/`, at most 200 characters) makes the file malformed, and nothing is sent. A secret that Databricks refuses for the scope gives the fixed refusal message, which carries no token or secret.

The narrowest scope is `postgres`. Databricks' API reference lists it as the only scope for `POST /api/2.0/postgres/credentials`, the call that gives the database credential, and for the other Postgres project, branch, endpoint and database calls. A client secret made for `postgres`, with `scope` set to `postgres` in the sign-in file, should be all the API needs. Checked on 2026-12-08 by a person on a throwaway project: a secret limited to `postgres` signs in, and a secret limited to read access is refused. The principals module in the access layer should make the client secret with this scope, and the file should name it, in a later change.

## A role that already exists

The role step makes the API's role only when it is not there, and then limits it. PostgreSQL 16 lets a role alter another role only if it is a superuser or holds the ADMIN option on it, which the creator of a role gets. The project's administrator is not a superuser. So a role that the administrator did not make cannot be limited by the step.

A Lakebase run now asks that question straight after the step that makes the role, before any statement that changes the role. If the role exists and the administrator may not alter it, the run stops with a fixed message that names the step and says what a person does: delete the role in the project's Roles page and run the step again. The message holds no host, role name or id. Nothing was changed, so a second run stops in the same place. A role the administrator made, or has the ADMIN option on, goes through as before. A test with a stand-in database shows the stop, and a test on real Postgres shows the question for a role the administrator did not make, for one it was given ADMIN on, and for one it made.

Found by a person on a throwaway project on 2026-12-08. The project's administrator is a Databricks service principal (decision D-29). The role function makes the role for the API's service principal, and the administrator that runs it holds the ADMIN option on it, so the step limits it and finishes. Neither giving the principal its workspace access nor giving it the project permission made the role before the step ran. The role the function makes can log in and nothing more, until the step limits it and hands it the ledger's schema. The first apply therefore works in the order the layers already run: the access layer makes the principal and gives it workspace access and the project permission, then the one-off unit makes the role. A role that someone else made first still stops the step at the check above, with the fixed message.

## Proposed order

1. D-26: approve who makes the workspace (a person).
2. I-01wa: move the environment to the UK geography. I-01vf: refuse Lakebase where it is not offered. S-08: the Databricks credential for the workflow (a person reviews).
3. I-01wb, I-01wc, I-01wd: network and workspaces.
4. I-01we: principals. K-24bd, K-24bj, K-24bk: the kernel's side.
5. I-01wfa to I-01wfe: the kinds, the Lakebase layers, the cells layer and every mixture of kinds. (I-01vc was folded into I-01wfc.)
6. I-01wg (a person): apply the UK environment and retire the Europe one.

## Sources

- Databricks, Lakebase release notes (AWS): https://docs.databricks.com/aws/en/release-notes/lakebase/
- Databricks, features with limited regional availability (AWS): https://docs.databricks.com/aws/en/resources/feature-region-support
- Databricks, features with limited regional availability (Google Cloud): https://docs.databricks.com/gcp/en/resources/feature-region-support
- Databricks, Lakebase release notes (Google Cloud): https://docs.databricks.com/gcp/en/release-notes/lakebase/
- Microsoft, Azure Databricks Lakebase projects: https://learn.microsoft.com/en-gb/azure/databricks/oltp/projects/manage-projects
