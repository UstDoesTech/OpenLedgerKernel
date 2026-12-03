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
| A role that owns only the ledger's schema | Roles are made through a Databricks function, not plain `CREATE ROLE`. | Needs a new step (K-24bj) |
| Private network and our own key | Private Link and the customer-managed key belong to the workspace. | Cannot be checked from the project (as now) |
| UK or Europe data stays there | Offered only in some regions (below). | Constrains where (D-25) |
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

The AWS cell that now runs (eu-north-1) therefore cannot move its database to Lakebase in place. A Lakebase cell is a new cell, in another region or on another cloud. D-25 asks where.

## Risks and how each is handled

1. **Commit durability is stated, but the README note is stale.** `infra/README.md` said Lakebase's commit behaviour was not documented. The Databricks pages describe the log being held by a majority of storage nodes before a commit returns. Prove it with a failover test against a real project, not from the page alone.
2. **Role creation differs.** A Lakebase role comes from a Databricks function in an extension. The administrator role must be able to call it. K-24bj builds the step and a person confirms it on a real project.
3. **Sign-in secret.** The API's `lakebase_oauth` source reads a client secret from a file. AWS federation would remove the file. K-24bd decides this per cloud and keeps the secret out of any output.
4. **Connection life and failover.** The kernel must open a fresh connection with a fresh token and must not retry a write that may have happened unless it is idempotent. K-24bk.
5. **Workspace settings.** Private Link and the key are set once per workspace by a person. The module keeps refusing a Lakebase cell until the caller states both.
6. **Postgres version.** Pinned to 16 in the module. Self-hosted and managed cells use 16 too. Do not move one form alone.

## Proposed order

1. D-25: pick the region and cloud (a person).
2. I-01vf: refuse a Lakebase cell where it is not offered.
3. K-24bd (exists): the API's sign-in as a service principal.
4. K-24bk: reconnect and token expiry, proven with simulated sources and the three-node harness.
5. K-24bj: the application role step.
6. I-01vc (exists): the cells layer for a Lakebase cell, then a person applies it.

## Sources

- Databricks, Lakebase release notes (AWS): https://docs.databricks.com/aws/en/release-notes/lakebase/
- Databricks, features with limited regional availability (AWS): https://docs.databricks.com/aws/en/resources/feature-region-support
- Databricks, features with limited regional availability (Google Cloud): https://docs.databricks.com/gcp/en/resources/feature-region-support
- Databricks, Lakebase release notes (Google Cloud): https://docs.databricks.com/gcp/en/release-notes/lakebase/
- Microsoft, Azure Databricks Lakebase projects: https://learn.microsoft.com/en-gb/azure/databricks/oltp/projects/manage-projects
