# Implementation plan

Related: [Core banking design](design.md) · [API design](api-design.md) · [Agent rules](../AGENTS.md) · [Task graph](../plan/tasks.yaml)

This plan takes the open ledger kernel from a Python reference to a stable, released, open-source Rust kernel, proven on real UK clouds. It is a graph of tasks that AI agents pick up, build, test and merge while people own the decisions and the gate. [`plan/tasks.yaml`](../plan/tasks.yaml) is the source of truth. The tables and graphs below are generated from it, and [`AGENTS.md`](../AGENTS.md) sets the rules every agent follows.

The commercial add-on (command engine, products, payments, agents, data, console and launch) is planned in a separate private repository. It starts from the release that Gate 1 tags, so the kernel has to be stable before any of it can be built.

## How to use this plan

1. **Pick a task.** Its status is `todo`, every task in `depends_on` is `done`, its owner is not `human`, and no open pull request has its id in the title.
2. **Check its decisions.** If a listed decision is still open, build behind an interface using the proposed default as an in-memory or simulated implementation. Do not ship the vendor-specific part.
3. **Claim it.** Open a draft pull request titled `[<id>] <title>` from a branch named `task/<id>-<slug>`, setting the task to `in_progress` in `plan/tasks.yaml`.
4. **Build to the acceptance lines.** Each line is a check that must be true, normally proven by a test that runs in CI.
5. **Finish.** Set the task to `done`, run `python plan/render.py`, and merge when every required check is green.

Tasks sized `L` are split into smaller tasks in the task graph before anyone starts them. Human-owned tasks (the gate) are decided by people and never claimed by agents.

## Code layout

The production services are Rust. The Python harness stays as the reference implementation until the Rust conformance suite reaches parity (T-01).

| Path | Language | Holds | Design |
| --- | --- | --- | --- |
| `crates/ledger-core` | Rust | Money, identifiers, journals, invariants; no I/O | [Data model](design.md#data-model) |
| `crates/ledger-store` | Rust and SQL | Migrations, single-round-trip legs, holds, in-transit journals | [The ledger kernel](design.md#the-ledger-kernel) |
| `crates/ledger-repl` | Rust | Outbox relay, batched apply, fencing, quarantine, strong tier | [Replication](design.md#replication) |
| `crates/control-plane` | Rust | Leases, epochs, fences, failover; in-memory and etcd | [Failover](design.md#failover) |
| `crates/ledger-check`, `crates/ledgerctl` | Rust | Invariant checks and the operator command line | [Invariants](design.md#invariants-checked-continuously) |
| `crates/node-agent` | Rust | The agent that runs beside a self-hosted Postgres node | [Self-hosted Postgres](self-hosted-postgres.md) |
| `crates/api` | Rust | The walking-skeleton write path: accounts and transfers over HTTP | [API design](api-design.md) |
| `crates/conformance` | Rust | Scenario, fault-injection and randomised tests | [Conformance](conformance.md) |
| `infra/` | OpenTofu | Three UK clouds, cells, control plane, connectivity | [Infrastructure](infrastructure.md) |
| `ledger/`, `tests/` | Python | Reference harness, retired from active development after T-01 | [Conformance](conformance.md) |

## The gate

| Phase | Goal | Gate |
| --- | --- | --- |
| Stable open kernel | A production-grade Rust ledger kernel, proven on real UK clouds with real network faults, with a thin write path on top | Drills pass on three UK clouds with promotion inside 15 s; latency inside budget; seven clean nightly randomised runs; a first entry made through the API; a v1.0 release tagged |

Gate 1 is a human task. It closes the open kernel, and the commercial add-on builds only on the release it tags.

## Decisions that block work

These are human decisions. A task that lists one can still be built up to its interface, using the proposed default where there is one.

<!-- generated:decisions -->
| Decision | Status | Proposed default, or the decision | Blocks |
| --- | --- | --- | --- |
| **D-02** Managed Postgres service per cloud, and whether Lakebase is available in the UK regions needed | Decided | Any vanilla PostgreSQL 16 will do, with no extensions and no logical replication slots, whether managed on any cloud, self-hosted or Neon for development. Lakebase is the default where Databricks runs. The product does not matter. (Ust Oldfield, 2026-11-14) | None |
| **D-03** Control plane technology across three clouds | Decided | etcd v3, five members spread over the three clouds by default. It must also run with a minimum of three members, because some geographies have only one region. (Ust Oldfield, 2026-11-14) | None |
| **D-14** Latency budget - same-cell leg, cross-cell transfer and strong-tier acknowledgement, p50 and p95 | Open | Build I-02 as measurement only and record the p50 and p95 of each leg between the three UK clouds. Then set the budget from what those numbers show, and decide D-14 in a pull request. No target is set before the measurement. (Ust Oldfield, 2026-12-10) | I-02 |
| **D-16** Where the credentialed workflows run once the code is public | Decided | The credentialed workflows run on the public repository. Its workflow logs are readable by anyone, so S-07's guards are required, not optional. That means no plan output or identifiers in a log, dispatch only from main, a named approver, and cloud trust pinned to that repository's environment. (Ust Oldfield, 2026-11-19) | None |
| **D-17** Where the certificate authority's key lives | Decided | One central authority, held in AWS, not one per cloud. Its key is in a KMS that the signer can use but nobody can export. Certificates last 30 days and are re-issued every 10. Cell credentials are re-issued every 7 days, and when a cell is removed. Every cell trusts the authority's public certificate, so no cell calls AWS to check one. (Ust Oldfield, 2026-11-20) | None |
| **D-18** How the rotation identities are made, and who may make them | Decided | OpenTofu makes the rotation identities, in a layer applied by infra-apply. The applying identity may create only those identities, bounded by a permissions boundary in AWS, a custom role in Azure and a deny policy in Google Cloud. Entering the outputs as the environment's secrets stays a person's step. (Ust Oldfield, 2026-11-20) | None |
| **D-19** Which database credential the API uses, and who writes it | Decided | A dedicated application role per cell, made by the node agent on the primary's first start, which writes that role's connection string into the cell's API secret. Until then the run copies the administrator's connection into db.conn, for proving environments only. (Ust Oldfield, 2026-11-20) | None |
| **D-20** How the kernel's basic UI is built and served | Decided | Decided 2026-12-09 by the owner: confirmed as proposed and as built in UI-01 to UI-13. The basic page is plain HTML, CSS and JavaScript with no framework, no build step and no request to another site, served by each cell at /ui from files compiled into the binary, with the token kept in memory only. | None |
| **D-21** How a person signs in to the kernel's basic UI | Decided | Accepted as proposed, and built (K-21, K-23d, K-22, UI-01). A-06 replaces it behind the same trait. (Ust Oldfield, 2026-12-10) | None |
| **D-22** Whether and how a cell's API and page are reachable from the internet | Decided | The AWS cell gets an internet-facing application load balancer, and Azure and Google Cloud stay private. It takes HTTPS only, on a name the owner gives, with a certificate from AWS Certificate Manager, and passes traffic to the API machine over HTTPS on its own port. It takes connections only from ranges the owner lists, with a rate limit from AWS WAF, and none at all until a range is listed. The whole internet (0.0.0.0/0) is refused until each address has its own sign-in limit (K-23d). The page is served by the cell behind it and manages only that cell. The edge subnets and their route to the internet are a tier of their own, so the private tiers never get a route to the internet. (Ust Oldfield, 2026-11-24, in conversation. An agent proposed the shape, and merging the pull request that adds this decision approves it.) | None |
| **D-24** Who makes a managed cell's application role, and how the API proves who it is | Decided | For a managed cell, including Lakebase, the application role is an identity that the cell's own cloud or Databricks assigns to a database role, with no password. That is a managed identity, a service account, an IAM role or a service principal. The API signs in as that identity and gets a short-lived token from its machine's own identity when it connects. The administrator's credential is never copied to the API or into any secret the API reads. Self-hosted cells keep D-19. (Ust Oldfield, 2026-11-25) | None |
| **D-25** Where the first Lakebase cell runs | Decided | The proving deployment moves to the UK geography, so its AWS cell runs in London (eu-west-2) and its Azure cell in UK South. Google Cloud stays as it is, in London, where Lakebase is not offered, so that cell is self-hosted or managed. The system must run each cell on its own as self-hosted, managed or Lakebase, and any mixture of the three, wherever the cloud and region offer it. (Ust Oldfield, 2026-12-03) | None |
| **D-26** Who creates a cell's Databricks workspace, its networking and its principals | Decided | Accepted as proposed, with this addition. There are no Databricks accounts yet, and one is needed for each cloud that has a Lakebase cell (AWS and Azure). The account owner is Ust Oldfield. The owner's email address is never in the repository. It reaches the OpenTofu as a TF_VAR secret, so anyone who runs this on their own clouds supplies their own. (Ust Oldfield, 2026-12-03) | None |
| **D-27** How a whole environment is stood up and torn down | Decided | Accepted as proposed. A person approves once, at the start of Up, after reading the list of layers, and not once for each layer. Down keeps its own approval and the typed environment name. (Ust Oldfield, 2026-12-03) | None |
| **D-28** Whether a Lakebase cell may sign in with a client secret when federation of the machine's identity is not allowed | Decided | A state exception, for this case only. When federation is not allowed, the principals module makes a client secret and keeps it in a secret of its own that only the API machine may read. The secret is in OpenTofu's state, which is encrypted and readable only by the people and workflows that already hold the state. It is never an output, a variable or a log line, and federation stays the default and the preferred path. No other secret may be put in state. (Ust Oldfield, 2026-12-04) | None |
| **D-29** Who signs in as a Lakebase project's administrator for the one-off role step, and where that sign-in lives | Decided | The project's administrator is a Databricks service principal, kept apart from the API's. Its credentials are held in GitHub secrets, in the same environment and in the same way as any other service principal's credentials (see docs/credentialed-workflows.md). They are never in OpenTofu state, an output, a variable or a log line, so D-28's state exception is not widened. Federation stays the preferred path where the account allows it. How the credentials reach the one-off unit at run time is not decided here and is recorded in K-24bo. (Ust Oldfield, 2026-12-08) | None |
| **D-30** How a caller reaches the right cell | Decided | Decided 2026-12-08 by the owner. A caller uses one public name and never needs to know which cloud it reaches. The name is answered by health-checked DNS at Cloudflare, set to DNS only so each client address stays visible to the allow-list and the sign-in limits. Any cell may take a request. A cell that gets a command for an account it does not own forwards it to the home cell over the site-to-site links and relays the reply, and 421 wrong_home stays as the answer when the home cell cannot be reached directly. The name keeps working with any one whole cloud down: sign-in and reads are served by the remaining cells, and commands for accounts homed on the failed cloud follow the existing failover rules (accepted, then 503 home_unavailable). Forwarding keeps the tenant from the token, the idempotency key and the simulation hash unchanged. Each cell can check a token on its own. | None |
| **D-31** Where the Azure front gets its public certificate | Decided | Decided 2026-12-08 by the owner: the certificate renews by itself. The Azure front is an Application Gateway that reads its certificate from a Key Vault secret. A credentialed workflow, run by a schedule and by dispatch, asks a public certificate authority for the certificate with an ACME client, proves the name with a DNS record at Cloudflare, and writes the new version to that secret, with no person in the loop. Its Cloudflare token can edit DNS records in the one zone and nothing else, and is a GitHub secret held only by that workflow. The certificate and its key are never in OpenTofu state, an output, a variable or a log line. A person reviews the workflow before it is merged and approves its environment. | None |
| **D-32** How the page shows an amount of money | Decided | Decided 2026-12-09 by the owner: confirmed as proposed and as built in UI-04 (money.js). Amounts show in the currency's usual units with the whole minor units and the code beneath, made with integer arithmetic only, and a currency with no listed exponent is shown in minor units only. | None |
| **D-33** How the kernel models a payment to another bank | Decided | Decided 2026-12-09 by the owner: confirmed as proposed and as built in K-30, K-31 and UI-10. A payment to another bank is a transfer to a per-currency settlement account plus a payment record (held, sent, settled, returned), sent through a rail trait with only a simulator in this repository. A return is a reversing journal, and the payee's bank details are never stored. Real rails belong to the private add-on. | None |
| **D-34** How the kernel becomes post-quantum secure in transit | Decided | Decided 2026-12-09 by the owner. Key exchange first: every link the kernel controls offers the hybrid X25519MLKEM768 group and prefers it, so recorded traffic cannot be decrypted later. The Rust TLS stack (API listener, peer calls, etcd) moves from the ring provider to aws-lc-rs, and the licence policy in deny.toml is widened for aws-lc only, as a change a person reviews. The Postgres node image moves to PostgreSQL 18 on Debian 13, whose OpenSSL 3.5 offers ML-KEM, and sets ssl_groups. Signatures stay classical for now: the private PKI moves to ML-DSA in a later task, once the Rust and Postgres stacks can verify it. A link to a peer that offers no ML-KEM still works, because a hybrid is never weaker than its classical half, but each link says which group it used. | None |
| **D-35** Which Azure front gives clients a post-quantum key exchange | Decided | Decided 2026-12-10 by the owner: replace the Azure front. Azure Application Gateway has no hybrid key exchange group in any TLS policy, and Azure Front Door has one (a TLS key exchange policy, generally available November 2026). The Azure cell's public front becomes Front Door, with the key exchange policy set to offer X25519MLKEM768 and keep a classical group for clients that cannot use it. The certificate still comes from the Key Vault secret that the renewal workflow fills (D-31). The hybrid group protects the client-to-Front Door link only, because Front Door opens its own connection to the API. The Application Gateway is removed once Front Door is serving. | None |
| **D-36** How the Azure API accepts traffic only from Front Door | Decided | Decided 2026-12-10 by the owner: the proposed default. Front Door Standard. The API's network security group allows only the AzureFrontDoor.Backend service tag, and the API's front rule checks the Front Door ID header. Private Link on Premium is left for later if the exposure needs it. | None |
| **D-37** Which certificate the Azure API shows to Front Door | Decided | Accepted as proposed. The API serves the public certificate from its own port for Front Door, and keeps the private authority's certificate for the cell's own peers. (Ust Oldfield, 2026-12-10) | None |
<!-- /generated:decisions -->

## Tasks

The kernel is built first because everything else is a client of it. The order follows risk: the single-round-trip leg (K-03) fixes the latency the Neon run exposed, the in-transit journals (K-04) keep every cell's books balanced at every instant, and replication with fencing (R-01, R-02) carries the guarantees the harness proved. The conformance suite (T-01) then holds the Rust kernel to every behaviour the Python harness established, before real network faults (T-02) and randomised runs (T-03) push past what the harness could test. Infrastructure (I-01) runs in parallel. The walking skeleton (K-11 to K-13) puts a thin write path on the kernel so that a first entry can be made before the gate.

<!-- generated:phase-P1 -->
190 of 199 tasks done.

```mermaid
flowchart LR
  F_01["F-01<br/>Rust workspace and CI"]
  F_02["F-02<br/>Local three-node environment with fault proxy"]
  F_03["F-03<br/>Plan tooling and validation"]
  K_01["K-01<br/>Ledger domain types"]
  K_02["K-02<br/>Schema v1 migrations"]
  K_03["K-03<br/>Single-round-trip ledger leg"]
  K_04["K-04<br/>Cross-cell journals through in-transit accounts"]
  K_05["K-05<br/>Holds and available balance"]
  K_06["K-06<br/>Invariant checker"]
  K_07["K-07<br/>ISO 4217 currency list, refreshable from the official source"]
  C_01["C-01<br/>Control plane interface and in-memory implementation"]
  C_02["C-02<br/>etcd control plane"]
  R_01["R-01<br/>Outbox relay and batched apply"]
  R_02["R-02<br/>Fencing and quarantine on apply"]
  R_03["R-03<br/>Strong durability tier"]
  C_03["C-03<br/>Failover orchestrator"]
  T_01["T-01<br/>Conformance suite ported from the harness"]
  T_02["T-02<br/>Real network fault injection"]
  K_08["K-08<br/>Node-side lease guard"]
  K_09["K-09<br/>Recover cross-cell journals by current home"]
  K_10["K-10<br/>Generalise the ledger kernel's vocabulary"]
  K_11["K-11<br/>Write path skeleton, the API service and opening accounts"]
  K_12["K-12<br/>Write path skeleton, transfers over HTTP"]
  K_14["K-14<br/>Write path skeleton, cells call each other for cross-cell transfers"]
  K_15["K-15<br/>The API reaches etcd over mutual TLS"]
  K_13["K-13<br/>Write path skeleton, run the API next to each cell"]
  K_16["K-16<br/>Run the API machines in the Europe environment"]
  K_17["K-17<br/>Issue and rotate the API's certificates and cell credentials"]
  K_18a["K-18a<br/>Issue the etcd members' certificates from the same authority (the rotation)"]
  K_18c["K-18c<br/>Let the rotation identities write the etcd members' secrets"]
  K_18b["K-18b<br/>Let the rotate-credentials workflow read the control plane and say how to use it"]
  K_19a["K-19a<br/>Let the API trust a database CA, and make the first start say why it cannot connect"]
  K_19b["K-19b<br/>Fill each API secret's database connection and the proving tenant's tokens"]
  K_19c["K-19c<br/>Make the rotation identities with OpenTofu"]
  K_19e["K-19e<br/>Let the rotation role read state and write logs under the buckets' own keys"]
  K_19f["K-19f<br/>Say which cloud a failed rotation command was for, and why"]
  K_19g["K-19g<br/>Warn when the Azure Key Vault secrets are missing from the rotation environment"]
  K_19h["K-19h<br/>Say which tool and why when a cell's administrator credential cannot be read"]
  K_19i["K-19i<br/>Let a proving run list the versions of a cell's administrator secret"]
  K_19j["K-19j<br/>Name the cloud when a cell has no administrator credential yet"]
  K_19k["K-19k<br/>Do not take Azure's placeholder for an administrator credential"]
  K_20a["K-20a<br/>Show each self-hosted cell's nodes and certificate secrets in the cells layer's outputs"]
  K_20b["K-20b<br/>Issue each self-hosted cell's database node certificates from the authority"]
  K_20c["K-20c<br/>Document the order of a first proving run and what a first run needs"]
  K_20d["K-20d<br/>Let the Azure machines send HTTPS to the private endpoints"]
  K_20e["K-20e<br/>Boot Flatcar on Google Cloud without Secure Boot"]
  K_20f["K-20f<br/>Let Google Cloud machines be stopped for an update to their shielded settings"]
  K_20g["K-20g<br/>Run steps 4 to 6 of the first entry in one script"]
  K_21["K-21<br/>Sign in to the API with a username and password"]
  K_20h["K-20h<br/>Let infra-apply replace one API machine"]
  K_20i["K-20i<br/>Runbook for rolling a new API image onto running cells"]
  K_20j["K-20j<br/>Let replacing an Azure API machine recreate its role assignments"]
  K_24a["K-24a<br/>Let the service sign in to a managed database as its machine's identity"]
  K_24ba["K-24ba<br/>Let the AWS managed cell's API machine sign in to its database by identity"]
  K_24bb["K-24bb<br/>Let the Azure managed cell's API machine sign in to its database by identity"]
  K_24bc["K-24bc<br/>Let the Google Cloud managed cell's API machine sign in to its database by identity"]
  K_24bd["K-24bd<br/>Let the Lakebase cell's API sign in to its database with a service principal"]
  K_24ca["K-24ca<br/>Make the AWS managed cell's application role and give it only the ledger's schema"]
  K_24cc["K-24cc<br/>Let an API machine make its managed cell's application role, once"]
  K_24cd["K-24cd<br/>Let a Google Cloud API machine make its managed cell's application role, once"]
  K_24cda["K-24cda<br/>Let an Azure API machine make its managed cell's application role, once"]
  K_24ce["K-24ce<br/>Carry the sign-in user of an Azure or Google Cloud cell through the rotation manifest"]
  K_24cb["K-24cb<br/>Make the other managed cells' application roles and give them only the ledger's schema"]
  K_24d["K-24d<br/>Write a managed cell's connection and database authority in rotate-credentials"]
  K_24e["K-24e<br/>Let the service read how it signs in to its database from its secret"]
  K_24f["K-24f<br/>Give rotate-credentials the public database CA bundle of a managed AWS cell"]
  K_24g["K-24g<br/>Give rotate-credentials the public database CA bundle of a managed Azure cell"]
  K_24gb["K-24gb<br/>Give rotate-credentials the public database CA bundle of a managed Google Cloud cell"]
  K_24h["K-24h<br/>Clear a managed cell's sign-in leftovers when rotate-credentials runs for a self-hosted cell"]
  K_24i["K-24i<br/>Let the cells layer set the kind of each cloud's cell on its own"]
  I_01vd["I-01vd<br/>Runbook for moving the proving environment to managed cells, and back"]
  I_01vf["I-01vf<br/>Refuse a Lakebase cell in a region where Lakebase is not offered"]
  K_24bj["K-24bj<br/>Make a Lakebase cell's application role and give it only the ledger's schema"]
  K_24bn["K-24bn<br/>Write the runbook for proving a Lakebase cell on a real project by hand"]
  K_24bo["K-24bo<br/>Let a Lakebase cell's API machine make its application role, once"]
  K_24bp["K-24bp<br/>Let the Lakebase role step cope with a role that already exists"]
  K_24bq["K-24bq<br/>Let the Lakebase sign-in file name the scope it asks for"]
  K_24br["K-24br<br/>Give the sign-in token calls a longer limit and a retry"]
  K_24bt["K-24bt<br/>Let the rotation identity write the Lakebase administrator's secret, and nothing more"]
  K_24bs["K-24bs<br/>Carry the Lakebase administrator's credentials from GitHub into its cloud secret"]
  K_24bk["K-24bk<br/>Prove the API recovers when a Lakebase connection ends"]
  K_24bl["K-24bl<br/>Let the API sign in to Lakebase by federation of its own identity, with no client secret"]
  K_24bm["K-24bm<br/>Write a Lakebase cell's db.conn and db-sign-in when rotate-credentials runs"]
  S_08["S-08<br/>Let the credentialed workflow apply Databricks account-level layers"]
  S_09["S-09<br/>Let infra-environment give the Databricks provider its credential"]
  I_01wa["I-01wa<br/>Move the proving deployment's environment to the UK geography"]
  I_01wb["I-01wb<br/>Network a Lakebase cell's Databricks workspace on AWS"]
  I_01wc["I-01wc<br/>Create the serverless Databricks workspace on AWS with Private Link and a customer-managed key"]
  I_01wd["I-01wd<br/>Create the Databricks workspace on Azure with Private Link and a customer-managed key"]
  I_01we["I-01we<br/>Create the Lakebase cell's service principal and its federation inside the workspace"]
  I_01wfa["I-01wfa<br/>Accept lakebase as a cell kind, refuse it where it is not offered, and gate the workspace layers"]
  I_01wfb["I-01wfb<br/>Make the lakebase-aws and lakebase-azure layers that make each Lakebase cell's project"]
  I_01wfc["I-01wfc<br/>Let the cells layer run a cell as Lakebase by reading the project from state"]
  I_01wfd["I-01wfd<br/>Make the lakebase-access-aws and lakebase-access-azure layers that make each cell's principal and permission"]
  I_01wfe["I-01wfe<br/>Prove every mixture of cell kinds and document how to choose them"]
  I_01wh["I-01wh<br/>Create a Databricks account on each cloud and hold its credentials"]
  I_01wi["I-01wi<br/>Make the workspace-aws layer"]
  I_01wj["I-01wj<br/>Make the workspace-azure layer"]
  I_01wg["I-01wg<br/>Apply the UK environment and retire the Europe proving cells"]
  I_04a["I-04a<br/>Describe an environment's whole lifecycle in one committed file"]
  I_04b["I-04b<br/>Make every layer of a disposable environment destroyable and re-creatable at once"]
  I_04c["I-04c<br/>Stand up a whole environment with one dispatch"]
  I_04d["I-04d<br/>Tear down a whole disposable environment with one dispatch"]
  I_04e["I-04e<br/>Check that nothing is left after an environment is torn down"]
  I_04f["I-04f<br/>Write the runbook for a fresh environment, and for trashing one"]
  I_01ve["I-01ve<br/>Bring the managed cells runbook up to date for Azure and Google Cloud"]
  K_25["K-25<br/>Apply the ledger schema to a deployed cell from its API machine"]
  K_23a["K-23a<br/>Edge subnets and a route to the internet on AWS, for the load balancer only"]
  K_23b["K-23b<br/>A load balancer in front of the AWS API, from named ranges only"]
  K_23c["K-23c<br/>Runbook for putting the AWS API and page on the internet, and taking them off"]
  K_23e["K-23e<br/>Let infra-apply replace the AWS API machine when a load balancer is in front of it"]
  K_23d["K-23d<br/>Limit sign-in failures for each address, not only each username"]
  K_22["K-22<br/>The proving run makes a test user for the UI"]
  UI_01["UI-01<br/>Serve a basic page from the API, with sign-in"]
  UI_02["UI-02<br/>Check a cell, open an account and read its balances in the page"]
  UI_03["UI-03<br/>Make a transfer in the page"]
  K_27["K-27<br/>List the accounts a person can see"]
  K_28["K-28<br/>Read an account's entries and a journal"]
  K_29["K-29<br/>Say whether a transfer was new or a repeat, and what a cell's status holds"]
  K_30["K-30<br/>Pay another bank through a settlement account and a simulated rail"]
  K_31["K-31<br/>Read a payment's state and drive the simulator"]
  K_32["K-32<br/>Decode percent signs in query values"]
  UI_04["UI-04<br/>Give the page a shell, themes and shared money formatting"]
  UI_05["UI-05<br/>Accounts screen"]
  UI_06["UI-06<br/>Overview screen"]
  UI_07["UI-07<br/>Move money inside the ledger, with a review step and a receipt"]
  UI_08["UI-08<br/>Activity screen"]
  UI_09["UI-09<br/>First-run walkthrough"]
  UI_10["UI-10<br/>Pay another bank screen"]
  UI_11["UI-11<br/>Products screen"]
  UI_12["UI-12<br/>Payees and limits screen, kept in the page"]
  UI_13["UI-13<br/>Check every screen end to end, and update the README"]
  K_19da["K-19da<br/>Let the node agent set one entry of a cell's API secret"]
  K_19db["K-19db<br/>Make each cell's application role on the primary's first start"]
  K_19dc["K-19dc<br/>Let each self-hosted node's identity write one API secret in its own cloud"]
  K_19dd["K-19dd<br/>Stop the credentials run reading the administrator's credential"]
  T_03["T-03<br/>Randomised fault testing"]
  I_01a["I-01a<br/>Infrastructure code scaffold, CI checks and UK-region guard"]
  I_01g["I-01g<br/>Geo-aware region policy, starting with the UK geo"]
  I_01h["I-01h<br/>Region guard ignores attribute names that only contain 'location'"]
  I_01b["I-01b<br/>Network modules for AWS London, Azure UK South and Google Cloud London"]
  I_01c["I-01c<br/>Private cross-cloud connectivity"]
  I_01d["I-01d<br/>Postgres module with a provider setting"]
  I_01e["I-01e<br/>Control plane module (etcd across three clouds)"]
  I_01i["I-01i<br/>Container image for self-hosted Postgres"]
  I_01j["I-01j<br/>Run the Postgres image inside a customer's network"]
  I_01ka["I-01ka<br/>Node agent keeps the administrator's credential in the cloud's secret store"]
  I_01kb["I-01kb<br/>Self-hosted modules run the container image"]
  I_01kc["I-01kc<br/>TLS material reaches self-hosted cloud nodes"]
  I_01m["I-01m<br/>Gated infrastructure workflow"]
  I_01n["I-01n<br/>Enable the Europe geo (north Europe) for proving"]
  I_01oa["I-01oa<br/>Europe root environment, networks layer"]
  I_01ob["I-01ob<br/>Europe root environment, private access and interconnect layers"]
  I_01oca["I-01oca<br/>Europe Azure Key Vault reachable by the plan and apply runs"]
  I_01ocb["I-01ocb<br/>Europe control plane layer and its keys, registries and identities"]
  I_01occ["I-01occ<br/>Europe cell layer for a tenant"]
  I_01p["I-01p<br/>Image manifest, and the control plane layer reads its images from it"]
  I_01q["I-01q<br/>Europe registries layer, before the control plane"]
  I_01r["I-01r<br/>Publish images workflow for etcd"]
  I_01sa["I-01sa<br/>Keep the pinned Flatcar release as GitHub Release assets"]
  I_01sae["I-01sae<br/>Pin the checksums of the Flatcar files"]
  I_01sb["I-01sb<br/>Import Flatcar into AWS as an AMI"]
  I_01sc["I-01sc<br/>Import Flatcar into Azure as a managed image"]
  I_01sd["I-01sd<br/>Import Flatcar into Google Cloud as a Compute Engine image"]
  I_01se["I-01se<br/>Make the environment sequence import Flatcar before the layers that need it"]
  I_01t["I-01t<br/>Build and publish the Postgres node image to GitHub Container Registry"]
  I_01u["I-01u<br/>Publish the Postgres node image to each tenant repository"]
  I_01va["I-01va<br/>Europe cells layer, self-hosted cells for the first tenant"]
  I_01vb["I-01vb<br/>Europe cells layer, managed cells"]
  I_01l["I-01l<br/>Root environment for the UK geo"]
  I_01f["I-01f<br/>Apply the infrastructure to the three UK accounts"]
  I_02["I-02<br/>Region-to-region latency measurement"]
  I_03["I-03<br/>Failover drills on the UK clouds"]
  K_26["K-26<br/>Forward a command for an account the cell does not own to its home cell"]
  I_04["I-04<br/>One health-checked public name for the API, answered at Cloudflare"]
  I_06a["I-06a<br/>A public address for the Google Cloud cell's API, read by the public name"]
  I_06b["I-06b<br/>A public address for the Azure cell's API, read by the public name"]
  I_06c["I-06c<br/>The Azure front's certificate is issued and renewed by a workflow"]
  I_05["I-05<br/>Prove the public name through the loss of a whole cloud"]
  I_07["I-07<br/>Write the runbook for standing up the UK environment"]
  GATE_1{{"GATE-1<br/>Gate 1: stable open kernel"}}
  S_04["S-04<br/>Apache-2.0 licence for the repository"]
  S_05["S-05<br/>Publish the kernel and infrastructure to OpenLedgerKernel"]
  S_07["S-07<br/>Credentialed workflows for the public repository"]
  S_10["S-10<br/>Move the Rust TLS stack to aws-lc-rs and offer hybrid ML-KEM on every link"]
  S_11["S-11<br/>Move the Postgres node image to PostgreSQL 18 on Debian 13 and offer ML-KEM"]
  S_12["S-12<br/>Offer hybrid ML-KEM at each cloud's public front where the cloud supports it"]
  S_13["S-13<br/>Sign the private PKI with ML-DSA"]
  S_14["S-14<br/>Prove the API image's own Postgres link uses ML-KEM"]
  S_15["S-15<br/>Move the Google provider to 7.34 or later and set post-quantum key exchange on the front"]
  S_16a["S-16a<br/>An Azure Front Door module with a post-quantum key exchange policy"]
  S_16b["S-16b<br/>Switch the Azure cell's public address to Front Door and remove the Application Gateway"]
  S_17["S-17<br/>Make Europe a live environment on the live modules"]
  S_16c["S-16c<br/>The renewal workflow imports the Azure certificate as a Key Vault certificate"]
  S_16d["S-16d<br/>The API's public listener can serve its own certificate"]
  S_16e["S-16e<br/>The renewal workflow also writes the public certificate pair into the Azure API secret"]
  S_16f["S-16f<br/>The API checks the Front Door id on its public listener"]
  S_16g["S-16g<br/>Delete the Application Gateway module once no environment keeps one"]
  UI_14["UI-14<br/>Encode the posting time in the Overview and Activity reads"]
  F_01 --> F_02
  F_01 --> K_01
  F_02 --> K_02
  K_01 --> K_02
  K_02 --> K_03
  K_03 --> K_04
  K_03 --> K_05
  K_02 --> K_06
  K_01 --> K_07
  K_01 --> C_01
  C_01 --> C_02
  F_02 --> C_02
  K_03 --> R_01
  R_01 --> R_02
  C_01 --> R_02
  R_01 --> R_03
  C_01 --> C_03
  R_02 --> C_03
  K_04 --> T_01
  K_05 --> T_01
  K_06 --> T_01
  R_02 --> T_01
  R_03 --> T_01
  C_03 --> T_01
  T_01 --> T_02
  C_02 --> T_02
  C_02 --> K_08
  T_02 --> K_08
  T_03 --> K_09
  T_03 --> K_10
  K_03 --> K_11
  K_08 --> K_11
  K_11 --> K_12
  K_04 --> K_12
  K_05 --> K_12
  K_12 --> K_14
  K_14 --> K_15
  K_14 --> K_13
  K_15 --> K_13
  S_05 --> K_13
  K_13 --> K_16
  K_15 --> K_16
  K_13 --> K_17
  S_07 --> K_17
  K_17 --> K_18a
  K_17 --> K_18c
  K_18a --> K_18b
  K_18c --> K_18b
  K_17 --> K_19a
  K_19a --> K_19b
  K_17 --> K_19c
  K_19c --> K_19e
  K_19e --> K_19f
  K_19f --> K_19g
  K_19f --> K_19h
  K_19h --> K_19i
  K_19i --> K_19j
  K_19j --> K_19k
  K_19c --> K_20a
  K_20a --> K_20b
  K_17 --> K_20b
  K_20b --> K_20c
  K_20b --> K_20d
  K_20d --> K_20e
  K_20e --> K_20f
  K_20f --> K_20g
  K_13 --> K_21
  K_20g --> K_20h
  K_20h --> K_20i
  K_20h --> K_20j
  K_22 --> K_24a
  I_01vb --> K_24ba
  K_24a --> K_24ba
  I_01vb --> K_24bb
  K_24a --> K_24bb
  I_01vb --> K_24bc
  K_24a --> K_24bc
  I_01vb --> K_24bd
  K_24a --> K_24bd
  I_01we --> K_24bd
  K_24ba --> K_24ca
  K_24ca --> K_24cc
  K_24d --> K_24cc
  K_24e --> K_24cc
  K_24cb --> K_24cd
  K_24cc --> K_24cd
  K_24cd --> K_24cda
  K_24cb --> K_24ce
  K_24ca --> K_24cb
  K_24bb --> K_24cb
  K_24bc --> K_24cb
  K_24bd --> K_24cb
  K_24a --> K_24d
  K_22 --> K_24d
  K_24d --> K_24e
  K_24d --> K_24f
  K_24f --> K_24g
  K_24g --> K_24gb
  K_24d --> K_24h
  K_24cc --> K_24i
  K_24d --> I_01vd
  K_24e --> I_01vd
  K_24f --> I_01vd
  K_24cc --> I_01vd
  I_01vb --> I_01vf
  K_24bd --> K_24bj
  K_24ca --> K_24bj
  K_24bj --> K_24bn
  K_24bl --> K_24bn
  K_24bm --> K_24bn
  K_24bn --> K_24bo
  K_24cda --> K_24bo
  K_24bn --> K_24bp
  K_24bn --> K_24bq
  K_24bk --> K_24br
  K_24bo --> K_24bt
  K_24bo --> K_24bs
  K_24bt --> K_24bs
  K_24a --> K_24bk
  K_24bd --> K_24bl
  K_24bd --> K_24bm
  S_07 --> S_08
  S_08 --> S_09
  I_01vb --> I_01wa
  I_01wa --> I_01wb
  I_01wb --> I_01wc
  S_08 --> I_01wc
  I_01wa --> I_01wd
  S_08 --> I_01wd
  I_01wc --> I_01we
  I_01wd --> I_01we
  I_01wi --> I_01we
  I_01wj --> I_01we
  I_01we --> I_01wfa
  I_01vf --> I_01wfa
  I_01wfa --> I_01wfb
  I_01wfb --> I_01wfc
  I_01wfc --> I_01wfd
  I_01wfd --> I_01wfe
  I_01wa --> I_01wh
  I_01wc --> I_01wi
  I_01wa --> I_01wi
  S_08 --> I_01wi
  I_01wd --> I_01wj
  I_01wa --> I_01wj
  S_08 --> I_01wj
  I_01wa --> I_01wg
  I_01wfe --> I_01wg
  I_01wh --> I_01wg
  I_01wi --> I_01wg
  I_01wj --> I_01wg
  I_01vb --> I_04a
  I_04a --> I_04b
  I_04a --> I_04c
  S_07 --> I_04c
  I_04b --> I_04d
  I_04c --> I_04d
  I_04d --> I_04e
  I_04c --> I_04f
  I_04d --> I_04f
  I_01vd --> I_01ve
  K_24bd --> I_01ve
  K_24cb --> I_01ve
  K_24gb --> I_01ve
  K_24i --> I_01ve
  K_13 --> K_25
  K_20h --> K_23a
  K_23a --> K_23b
  K_23b --> K_23c
  K_23b --> K_23e
  K_21 --> K_23d
  K_21 --> K_22
  K_21 --> UI_01
  UI_01 --> UI_02
  UI_02 --> UI_03
  K_12 --> K_27
  K_12 --> K_28
  K_12 --> K_29
  K_27 --> K_30
  K_29 --> K_30
  K_30 --> K_31
  K_28 --> K_32
  UI_03 --> UI_04
  K_07 --> UI_04
  UI_04 --> UI_05
  K_27 --> UI_05
  UI_05 --> UI_06
  K_28 --> UI_06
  K_29 --> UI_06
  UI_04 --> UI_07
  K_29 --> UI_07
  UI_07 --> UI_08
  K_28 --> UI_08
  UI_07 --> UI_09
  UI_05 --> UI_09
  UI_07 --> UI_10
  K_30 --> UI_10
  K_31 --> UI_10
  UI_05 --> UI_11
  K_30 --> UI_11
  UI_10 --> UI_12
  UI_06 --> UI_13
  UI_08 --> UI_13
  UI_09 --> UI_13
  UI_10 --> UI_13
  UI_11 --> UI_13
  UI_12 --> UI_13
  K_19b --> K_19da
  K_19da --> K_19db
  K_19da --> K_19dc
  K_19db --> K_19dd
  K_19dc --> K_19dd
  T_02 --> T_03
  F_01 --> I_01a
  I_01a --> I_01g
  I_01g --> I_01h
  I_01a --> I_01b
  I_01g --> I_01b
  I_01b --> I_01c
  I_01b --> I_01d
  I_01c --> I_01e
  I_01d --> I_01e
  I_01d --> I_01i
  I_01i --> I_01j
  I_01i --> I_01ka
  I_01ka --> I_01kb
  I_01d --> I_01kb
  I_01kb --> I_01kc
  I_01a --> I_01m
  I_01g --> I_01n
  I_01n --> I_01oa
  I_01m --> I_01oa
  I_01b --> I_01oa
  I_01oa --> I_01ob
  I_01c --> I_01ob
  I_01ob --> I_01oca
  I_01oca --> I_01ocb
  I_01e --> I_01ocb
  I_01kc --> I_01ocb
  I_01ocb --> I_01occ
  I_01ocb --> I_01p
  I_01p --> I_01q
  I_01q --> I_01r
  I_01oca --> I_01r
  I_01r --> I_01sa
  I_01sa --> I_01sae
  I_01sae --> I_01sb
  I_01sae --> I_01sc
  I_01sae --> I_01sd
  I_01sd --> I_01se
  I_01i --> I_01t
  I_01r --> I_01t
  I_01t --> I_01u
  I_01occ --> I_01u
  I_01u --> I_01va
  I_01kb --> I_01va
  I_01va --> I_01vb
  I_01e --> I_01l
  I_01kc --> I_01l
  I_01e --> I_01f
  I_01l --> I_01f
  I_01f --> I_02
  K_04 --> I_02
  R_03 --> I_02
  I_01f --> I_03
  T_01 --> I_03
  C_02 --> I_03
  K_25 --> K_26
  C_02 --> K_26
  K_26 --> I_04
  I_04 --> I_06a
  I_06a --> I_06b
  I_06b --> I_06c
  I_04 --> I_05
  I_06b --> I_05
  I_06c --> I_05
  I_03 --> I_05
  I_06c --> I_07
  I_05 --> GATE_1
  T_03 --> GATE_1
  I_02 --> GATE_1
  I_03 --> GATE_1
  K_11 --> GATE_1
  K_12 --> GATE_1
  K_13 --> GATE_1
  K_14 --> GATE_1
  K_15 --> GATE_1
  K_16 --> GATE_1
  K_17 --> GATE_1
  S_04 --> S_05
  S_05 --> S_07
  S_10 --> S_11
  S_10 --> S_12
  S_10 --> S_13
  S_11 --> S_13
  S_11 --> S_14
  S_12 --> S_15
  S_12 --> S_16a
  S_16a --> S_16b
  S_16c --> S_16b
  S_16d --> S_16b
  S_16e --> S_16b
  S_16f --> S_16b
  S_15 --> S_17
  S_16a --> S_16c
  S_16c --> S_16e
  S_16d --> S_16e
  S_16b --> S_16g
  K_32 --> UI_14
  classDef done fill:#E8F5EC,stroke:#166534,color:#14171C
  class F_01,F_02,F_03,K_01,K_02,K_03,K_04,K_05,K_06,K_07,C_01,C_02,R_01,R_02,R_03,C_03,T_01,T_02,K_08,K_09,K_10,K_11,K_12,K_14,K_15,K_13,K_16,K_17,K_18a,K_18c,K_18b,K_19a,K_19b,K_19c,K_19e,K_19f,K_19g,K_19h,K_19i,K_19j,K_19k,K_20a,K_20b,K_20c,K_20d,K_20e,K_20f,K_20g,K_21,K_20h,K_20i,K_20j,K_24a,K_24ba,K_24bb,K_24bc,K_24bd,K_24ca,K_24cc,K_24cd,K_24cda,K_24ce,K_24cb,K_24d,K_24e,K_24f,K_24g,K_24gb,K_24h,K_24i,I_01vd,I_01vf,K_24bj,K_24bn,K_24bo,K_24bp,K_24bq,K_24br,K_24bt,K_24bs,K_24bk,K_24bl,K_24bm,S_08,S_09,I_01wa,I_01wb,I_01wc,I_01wd,I_01we,I_01wfa,I_01wfb,I_01wfc,I_01wfd,I_01wfe,I_01wi,I_01wj,I_04a,I_04b,I_04c,I_04d,I_04e,I_04f,I_01ve,K_25,K_23a,K_23b,K_23c,K_23e,K_23d,K_22,UI_01,UI_02,UI_03,K_27,K_28,K_29,K_30,K_31,K_32,UI_04,UI_05,UI_06,UI_07,UI_08,UI_09,UI_10,UI_11,UI_12,UI_13,K_19da,K_19db,K_19dc,K_19dd,T_03,I_01a,I_01g,I_01h,I_01b,I_01c,I_01d,I_01e,I_01i,I_01j,I_01ka,I_01kb,I_01kc,I_01m,I_01n,I_01oa,I_01ob,I_01oca,I_01ocb,I_01occ,I_01p,I_01q,I_01r,I_01sa,I_01sae,I_01sb,I_01sc,I_01sd,I_01se,I_01t,I_01u,I_01va,I_01vb,I_01l,K_26,I_04,I_06a,I_06b,I_06c,S_04,S_05,S_07,S_10,S_11,S_12,S_14,S_15,S_16a,S_16b,S_17,S_16c,S_16d,S_16e,S_16f,S_16g,UI_14 done
```

| Task | Workstream | Depends on | Decisions | Size | Owner | Status |
| --- | --- | --- | --- | --- | --- | --- |
| **F-01** Rust workspace and CI | Foundation | None | None | S | Agent | Done |
| **F-02** Local three-node environment with fault proxy | Foundation | F-01 | None | S | Agent | Done |
| **F-03** Plan tooling and validation | Foundation | None | None | S | Agent | Done |
| **K-01** Ledger domain types | Ledger kernel | F-01 | None | S | Agent | Done |
| **K-02** Schema v1 migrations | Ledger kernel | F-02, K-01 | None | M | Agent | Done |
| **K-03** Single-round-trip ledger leg | Ledger kernel | K-02 | None | M | Agent | Done |
| **K-04** Cross-cell journals through in-transit accounts | Ledger kernel | K-03 | None | M | Agent | Done |
| **K-05** Holds and available balance | Ledger kernel | K-03 | None | S | Agent | Done |
| **K-06** Invariant checker | Ledger kernel | K-02 | None | S | Agent | Done |
| **K-07** ISO 4217 currency list, refreshable from the official source | Ledger kernel | K-01 | None | S | Agent | Done |
| **C-01** Control plane interface and in-memory implementation | Control plane and failover | K-01 | None | S | Agent | Done |
| **C-02** etcd control plane | Control plane and failover | C-01, F-02 | D-03 | M | Agent | Done |
| **R-01** Outbox relay and batched apply | Replication | K-03 | None | M | Agent | Done |
| **R-02** Fencing and quarantine on apply | Replication | R-01, C-01 | None | M | Agent | Done |
| **R-03** Strong durability tier | Replication | R-01 | None | S | Agent | Done |
| **C-03** Failover orchestrator | Control plane and failover | C-01, R-02 | None | M | Agent | Done |
| **T-01** Conformance suite ported from the harness | Testing and fault injection | K-04, K-05, K-06, R-02, R-03, C-03 | None | M | Agent | Done |
| **T-02** Real network fault injection | Testing and fault injection | T-01, C-02 | None | M | Agent | Done |
| **K-08** Node-side lease guard | Ledger kernel | C-02, T-02 | None | S | Agent | Done |
| **K-09** Recover cross-cell journals by current home | Ledger kernel | T-03 | None | S | Agent | Done |
| **K-10** Generalise the ledger kernel's vocabulary | Ledger kernel | T-03 | None | M | Agent | Done |
| **K-11** Write path skeleton, the API service and opening accounts | Ledger kernel | K-03, K-08 | None | M | Agent | Done |
| **K-12** Write path skeleton, transfers over HTTP | Ledger kernel | K-11, K-04, K-05 | None | M | Agent | Done |
| **K-14** Write path skeleton, cells call each other for cross-cell transfers | Ledger kernel | K-12 | None | M | Agent | Done |
| **K-15** The API reaches etcd over mutual TLS | Ledger kernel | K-14 | None | S | Agent | Done |
| **K-13** Write path skeleton, run the API next to each cell | Ledger kernel | K-14, K-15, S-05 | None | M | Agent | Done |
| **K-16** Run the API machines in the Europe environment | Ledger kernel | K-13, K-15 | None | S | Agent | Done |
| **K-17** Issue and rotate the API's certificates and cell credentials | Ledger kernel | K-13, S-07 | D-17 | M | Agent | Done |
| **K-18a** Issue the etcd members' certificates from the same authority (the rotation) | Ledger kernel | K-17 | None | S | Agent | Done |
| **K-18c** Let the rotation identities write the etcd members' secrets | Ledger kernel | K-17 | None | S | Agent | Done |
| **K-18b** Let the rotate-credentials workflow read the control plane and say how to use it | Ledger kernel | K-18a, K-18c | None | S | Agent | Done |
| **K-19a** Let the API trust a database CA, and make the first start say why it cannot connect | Ledger kernel | K-17 | None | S | Agent | Done |
| **K-19b** Fill each API secret's database connection and the proving tenant's tokens | Ledger kernel | K-19a | D-19 | S | Agent | Done |
| **K-19c** Make the rotation identities with OpenTofu | Infrastructure | K-17 | D-18 | M | Agent | Done |
| **K-19e** Let the rotation role read state and write logs under the buckets' own keys | Infrastructure | K-19c | None | S | Agent | Done |
| **K-19f** Say which cloud a failed rotation command was for, and why | Infrastructure | K-19e | None | S | Agent | Done |
| **K-19g** Warn when the Azure Key Vault secrets are missing from the rotation environment | Infrastructure | K-19f | None | S | Agent | Done |
| **K-19h** Say which tool and why when a cell's administrator credential cannot be read | Infrastructure | K-19f | None | S | Agent | Done |
| **K-19i** Let a proving run list the versions of a cell's administrator secret | Infrastructure | K-19h | None | S | Agent | Done |
| **K-19j** Name the cloud when a cell has no administrator credential yet | Infrastructure | K-19i | None | S | Agent | Done |
| **K-19k** Do not take Azure's placeholder for an administrator credential | Infrastructure | K-19j | None | S | Agent | Done |
| **K-20a** Show each self-hosted cell's nodes and certificate secrets in the cells layer's outputs | Infrastructure | K-19c | None | S | Agent | Done |
| **K-20b** Issue each self-hosted cell's database node certificates from the authority | Ledger kernel | K-20a, K-17 | None | M | Agent | Done |
| **K-20c** Document the order of a first proving run and what a first run needs | Infrastructure | K-20b | None | S | Agent | Done |
| **K-20d** Let the Azure machines send HTTPS to the private endpoints | Infrastructure | K-20b | None | S | Agent | Done |
| **K-20e** Boot Flatcar on Google Cloud without Secure Boot | Infrastructure | K-20d | None | S | Agent | Done |
| **K-20f** Let Google Cloud machines be stopped for an update to their shielded settings | Infrastructure | K-20e | None | S | Agent | Done |
| **K-20g** Run steps 4 to 6 of the first entry in one script | Infrastructure | K-20f | None | S | Agent | Done |
| **K-21** Sign in to the API with a username and password | Ledger kernel | K-13 | D-21 | M | Agent | Done |
| **K-20h** Let infra-apply replace one API machine | Infrastructure | K-20g | None | S | Agent | Done |
| **K-20i** Runbook for rolling a new API image onto running cells | Infrastructure | K-20h | None | S | Agent | Done |
| **K-20j** Let replacing an Azure API machine recreate its role assignments | Infrastructure | K-20h | None | S | Agent | Done |
| **K-24a** Let the service sign in to a managed database as its machine's identity | Ledger kernel | K-22 | None | M | Agent | Done |
| **K-24ba** Let the AWS managed cell's API machine sign in to its database by identity | Infrastructure | I-01vb, K-24a | None | S | Agent | Done |
| **K-24bb** Let the Azure managed cell's API machine sign in to its database by identity | Infrastructure | I-01vb, K-24a | None | S | Agent | Done |
| **K-24bc** Let the Google Cloud managed cell's API machine sign in to its database by identity | Infrastructure | I-01vb, K-24a | None | S | Agent | Done |
| **K-24bd** Let the Lakebase cell's API sign in to its database with a service principal | Infrastructure | I-01vb, K-24a, I-01we | None | S | Agent | Done |
| **K-24ca** Make the AWS managed cell's application role and give it only the ledger's schema | Ledger kernel | K-24ba | None | M | Agent | Done |
| **K-24cc** Let an API machine make its managed cell's application role, once | Ledger kernel | K-24ca, K-24d, K-24e | None | M | Agent | Done |
| **K-24cd** Let a Google Cloud API machine make its managed cell's application role, once | Ledger kernel | K-24cb, K-24cc | None | M | Agent | Done |
| **K-24cda** Let an Azure API machine make its managed cell's application role, once | Ledger kernel | K-24cd | None | M | Agent | Done |
| **K-24ce** Carry the sign-in user of an Azure or Google Cloud cell through the rotation manifest | Ledger kernel | K-24cb | None | S | Agent | Done |
| **K-24cb** Make the other managed cells' application roles and give them only the ledger's schema | Ledger kernel | K-24ca, K-24bb, K-24bc, K-24bd | None | S | Agent | Done |
| **K-24d** Write a managed cell's connection and database authority in rotate-credentials | Ledger kernel | K-24a, K-22 | None | S | Agent | Done |
| **K-24e** Let the service read how it signs in to its database from its secret | Ledger kernel | K-24d | None | S | Agent | Done |
| **K-24f** Give rotate-credentials the public database CA bundle of a managed AWS cell | Ledger kernel | K-24d | None | S | Agent | Done |
| **K-24g** Give rotate-credentials the public database CA bundle of a managed Azure cell | Ledger kernel | K-24f | None | S | Agent | Done |
| **K-24gb** Give rotate-credentials the public database CA bundle of a managed Google Cloud cell | Ledger kernel | K-24g | None | S | Agent | Done |
| **K-24h** Clear a managed cell's sign-in leftovers when rotate-credentials runs for a self-hosted cell | Ledger kernel | K-24d | None | S | Agent | Done |
| **K-24i** Let the cells layer set the kind of each cloud's cell on its own | Infrastructure | K-24cc | None | S | Agent | Done |
| **I-01vd** Runbook for moving the proving environment to managed cells, and back | Infrastructure | K-24d, K-24e, K-24f, K-24cc | None | S | Agent | Done |
| **I-01vf** Refuse a Lakebase cell in a region where Lakebase is not offered | Infrastructure | I-01vb | D-25 | S | Agent | Done |
| **K-24bj** Make a Lakebase cell's application role and give it only the ledger's schema | Ledger kernel | K-24bd, K-24ca | D-24 | M | Agent | Done |
| **K-24bn** Write the runbook for proving a Lakebase cell on a real project by hand | Ledger kernel | K-24bj, K-24bl, K-24bm | None | S | Agent | Done |
| **K-24bo** Let a Lakebase cell's API machine make its application role, once | Ledger kernel | K-24bn, K-24cda | D-29 | M | Agent | Done |
| **K-24bp** Let the Lakebase role step cope with a role that already exists | Ledger kernel | K-24bn | None | S | Agent | Done |
| **K-24bq** Let the Lakebase sign-in file name the scope it asks for | Ledger kernel | K-24bn | None | S | Agent | Done |
| **K-24br** Give the sign-in token calls a longer limit and a retry | Ledger kernel | K-24bk | None | S | Agent | Done |
| **K-24bt** Let the rotation identity write the Lakebase administrator's secret, and nothing more | Ledger kernel | K-24bo | None | S | Agent | Done |
| **K-24bs** Carry the Lakebase administrator's credentials from GitHub into its cloud secret | Ledger kernel | K-24bo, K-24bt | None | M | Agent | Done |
| **K-24bk** Prove the API recovers when a Lakebase connection ends | Ledger kernel | K-24a | None | S | Agent | Done |
| **K-24bl** Let the API sign in to Lakebase by federation of its own identity, with no client secret | Ledger kernel | K-24bd | D-28 | M | Agent | Done |
| **K-24bm** Write a Lakebase cell's db.conn and db-sign-in when rotate-credentials runs | Ledger kernel | K-24bd | None | S | Agent | Done |
| **S-08** Let the credentialed workflow apply Databricks account-level layers | Security and compliance | S-07 | D-26 | S | Agent | Done |
| **S-09** Let infra-environment give the Databricks provider its credential | Security and compliance | S-08 | D-26 | S | Agent | Done |
| **I-01wa** Move the proving deployment's environment to the UK geography | Infrastructure | I-01vb | D-25 | M | Agent | Done |
| **I-01wb** Network a Lakebase cell's Databricks workspace on AWS | Infrastructure | I-01wa | D-26 | M | Agent | Done |
| **I-01wc** Create the serverless Databricks workspace on AWS with Private Link and a customer-managed key | Infrastructure | I-01wb, S-08 | D-26 | M | Agent | Done |
| **I-01wd** Create the Databricks workspace on Azure with Private Link and a customer-managed key | Infrastructure | I-01wa, S-08 | D-26 | M | Agent | Done |
| **I-01we** Create the Lakebase cell's service principal and its federation inside the workspace | Infrastructure | I-01wc, I-01wd, I-01wi, I-01wj | D-24, D-26, D-28 | M | Agent | Done |
| **I-01wfa** Accept lakebase as a cell kind, refuse it where it is not offered, and gate the workspace layers | Infrastructure | I-01we, I-01vf | D-25 | M | Agent | Done |
| **I-01wfb** Make the lakebase-aws and lakebase-azure layers that make each Lakebase cell's project | Infrastructure | I-01wfa | D-26 | M | Agent | Done |
| **I-01wfc** Let the cells layer run a cell as Lakebase by reading the project from state | Infrastructure | I-01wfb | D-25 | M | Agent | Done |
| **I-01wfd** Make the lakebase-access-aws and lakebase-access-azure layers that make each cell's principal and permission | Infrastructure | I-01wfc | D-24, D-28 | M | Agent | Done |
| **I-01wfe** Prove every mixture of cell kinds and document how to choose them | Infrastructure | I-01wfd | D-25 | S | Agent | Done |
| **I-01wh** Create a Databricks account on each cloud and hold its credentials | Infrastructure | I-01wa | D-26 | S | Human | To do |
| **I-01wi** Make the workspace-aws layer | Infrastructure | I-01wc, I-01wa, S-08 | D-26 | M | Agent | Done |
| **I-01wj** Make the workspace-azure layer | Infrastructure | I-01wd, I-01wa, S-08 | D-26 | M | Agent | Done |
| **I-01wg** Apply the UK environment and retire the Europe proving cells | Infrastructure | I-01wa, I-01wfe, I-01wh, I-01wi, I-01wj | None | S | Human | To do |
| **I-04a** Describe an environment's whole lifecycle in one committed file | Infrastructure | I-01vb | D-27 | S | Agent | Done |
| **I-04b** Make every layer of a disposable environment destroyable and re-creatable at once | Infrastructure | I-04a | None | M | Agent | Done |
| **I-04c** Stand up a whole environment with one dispatch | Infrastructure | I-04a, S-07 | D-27 | M | Agent | Done |
| **I-04d** Tear down a whole disposable environment with one dispatch | Infrastructure | I-04b, I-04c | D-27 | M | Agent | Done |
| **I-04e** Check that nothing is left after an environment is torn down | Infrastructure | I-04d | None | S | Agent | Done |
| **I-04f** Write the runbook for a fresh environment, and for trashing one | Infrastructure | I-04c, I-04d | None | S | Agent | Done |
| **I-01ve** Bring the managed cells runbook up to date for Azure and Google Cloud | Infrastructure | I-01vd, K-24bd, K-24cb, K-24gb, K-24i | None | S | Agent | Done |
| **K-25** Apply the ledger schema to a deployed cell from its API machine | Ledger kernel | K-13 | None | M | Agent | Done |
| **K-23a** Edge subnets and a route to the internet on AWS, for the load balancer only | Infrastructure | K-20h | D-22 | S | Agent | Done |
| **K-23b** A load balancer in front of the AWS API, from named ranges only | Infrastructure | K-23a | D-22 | M | Agent | Done |
| **K-23c** Runbook for putting the AWS API and page on the internet, and taking them off | Infrastructure | K-23b | None | S | Agent | Done |
| **K-23e** Let infra-apply replace the AWS API machine when a load balancer is in front of it | Infrastructure | K-23b | None | S | Agent | Done |
| **K-23d** Limit sign-in failures for each address, not only each username | Ledger kernel | K-21 | D-21 | M | Agent | Done |
| **K-22** The proving run makes a test user for the UI | Infrastructure | K-21 | D-21 | S | Agent | Done |
| **UI-01** Serve a basic page from the API, with sign-in | Basic UI | K-21 | D-20, D-21 | M | Agent | Done |
| **UI-02** Check a cell, open an account and read its balances in the page | Basic UI | UI-01 | D-20 | M | Agent | Done |
| **UI-03** Make a transfer in the page | Basic UI | UI-02 | D-20 | S | Agent | Done |
| **K-27** List the accounts a person can see | Ledger kernel | K-12 | None | M | Agent | Done |
| **K-28** Read an account's entries and a journal | Ledger kernel | K-12 | None | M | Agent | Done |
| **K-29** Say whether a transfer was new or a repeat, and what a cell's status holds | Ledger kernel | K-12 | None | S | Agent | Done |
| **K-30** Pay another bank through a settlement account and a simulated rail | Ledger kernel | K-27, K-29 | D-33 | M | Agent | Done |
| **K-31** Read a payment's state and drive the simulator | Ledger kernel | K-30 | D-33 | S | Agent | Done |
| **K-32** Decode percent signs in query values | Ledger kernel | K-28 | None | S | Agent | Done |
| **UI-04** Give the page a shell, themes and shared money formatting | Basic UI | UI-03, K-07 | D-20, D-32 | M | Agent | Done |
| **UI-05** Accounts screen | Basic UI | UI-04, K-27 | D-20 | S | Agent | Done |
| **UI-06** Overview screen | Basic UI | UI-05, K-28, K-29 | D-20 | S | Agent | Done |
| **UI-07** Move money inside the ledger, with a review step and a receipt | Basic UI | UI-04, K-29 | D-20, D-32 | M | Agent | Done |
| **UI-08** Activity screen | Basic UI | UI-07, K-28 | D-20 | S | Agent | Done |
| **UI-09** First-run walkthrough | Basic UI | UI-07, UI-05 | D-20 | S | Agent | Done |
| **UI-10** Pay another bank screen | Basic UI | UI-07, K-30, K-31 | D-33 | M | Agent | Done |
| **UI-11** Products screen | Basic UI | UI-05, K-30 | D-20 | S | Agent | Done |
| **UI-12** Payees and limits screen, kept in the page | Basic UI | UI-10 | D-20 | S | Agent | Done |
| **UI-13** Check every screen end to end, and update the README | Basic UI | UI-06, UI-08, UI-09, UI-10, UI-11, UI-12 | D-20 | S | Agent | Done |
| **K-19da** Let the node agent set one entry of a cell's API secret | Ledger kernel | K-19b | D-19 | M | Agent | Done |
| **K-19db** Make each cell's application role on the primary's first start | Ledger kernel | K-19da | D-19 | M | Agent | Done |
| **K-19dc** Let each self-hosted node's identity write one API secret in its own cloud | Ledger kernel | K-19da | D-19 | M | Agent | Done |
| **K-19dd** Stop the credentials run reading the administrator's credential | Ledger kernel | K-19db, K-19dc | D-19 | S | Agent | Done |
| **T-03** Randomised fault testing | Testing and fault injection | T-02 | None | M | Agent | Done |
| **I-01a** Infrastructure code scaffold, CI checks and UK-region guard | Infrastructure | F-01 | None | M | Agent | Done |
| **I-01g** Geo-aware region policy, starting with the UK geo | Infrastructure | I-01a | None | S | Agent | Done |
| **I-01h** Region guard ignores attribute names that only contain "location" | Infrastructure | I-01g | None | S | Agent | Done |
| **I-01b** Network modules for AWS London, Azure UK South and Google Cloud London | Infrastructure | I-01a, I-01g | None | M | Agent | Done |
| **I-01c** Private cross-cloud connectivity | Infrastructure | I-01b | None | M | Agent | Done |
| **I-01d** Postgres module with a provider setting | Infrastructure | I-01b | D-02 | M | Agent | Done |
| **I-01e** Control plane module (etcd across three clouds) | Infrastructure | I-01c, I-01d | D-03 | M | Agent | Done |
| **I-01i** Container image for self-hosted Postgres | Infrastructure | I-01d | D-02 | M | Agent | Done |
| **I-01j** Run the Postgres image inside a customer's network | Infrastructure | I-01i | None | S | Agent | Done |
| **I-01ka** Node agent keeps the administrator's credential in the cloud's secret store | Infrastructure | I-01i | D-02 | M | Agent | Done |
| **I-01kb** Self-hosted modules run the container image | Infrastructure | I-01ka, I-01d | None | M | Agent | Done |
| **I-01kc** TLS material reaches self-hosted cloud nodes | Infrastructure | I-01kb | None | M | Agent | Done |
| **I-01m** Gated infrastructure workflow | Infrastructure | I-01a | None | M | Agent | Done |
| **I-01n** Enable the Europe geo (north Europe) for proving | Infrastructure | I-01g | None | S | Agent | Done |
| **I-01oa** Europe root environment, networks layer | Infrastructure | I-01n, I-01m, I-01b | None | M | Agent | Done |
| **I-01ob** Europe root environment, private access and interconnect layers | Infrastructure | I-01oa, I-01c | None | M | Agent | Done |
| **I-01oca** Europe Azure Key Vault reachable by the plan and apply runs | Infrastructure | I-01ob | None | S | Agent | Done |
| **I-01ocb** Europe control plane layer and its keys, registries and identities | Infrastructure | I-01oca, I-01e, I-01kc | None | M | Agent | Done |
| **I-01occ** Europe cell layer for a tenant | Infrastructure | I-01ocb | None | M | Agent | Done |
| **I-01p** Image manifest, and the control plane layer reads its images from it | Infrastructure | I-01ocb | None | S | Agent | Done |
| **I-01q** Europe registries layer, before the control plane | Infrastructure | I-01p | None | M | Agent | Done |
| **I-01r** Publish images workflow for etcd | Infrastructure | I-01q, I-01oca | None | M | Agent | Done |
| **I-01sa** Keep the pinned Flatcar release as GitHub Release assets | Infrastructure | I-01r | None | M | Agent | Done |
| **I-01sae** Pin the checksums of the Flatcar files | Infrastructure | I-01sa | None | S | Human | Done |
| **I-01sb** Import Flatcar into AWS as an AMI | Infrastructure | I-01sae | None | M | Agent | Done |
| **I-01sc** Import Flatcar into Azure as a managed image | Infrastructure | I-01sae | None | M | Agent | Done |
| **I-01sd** Import Flatcar into Google Cloud as a Compute Engine image | Infrastructure | I-01sae | None | M | Agent | Done |
| **I-01se** Make the environment sequence import Flatcar before the layers that need it | Infrastructure | I-01sd | None | M | Agent | Done |
| **I-01t** Build and publish the Postgres node image to GitHub Container Registry | Infrastructure | I-01i, I-01r | None | M | Agent | Done |
| **I-01u** Publish the Postgres node image to each tenant repository | Infrastructure | I-01t, I-01occ | None | M | Agent | Done |
| **I-01va** Europe cells layer, self-hosted cells for the first tenant | Infrastructure | I-01u, I-01kb | None | M | Agent | Done |
| **I-01vb** Europe cells layer, managed cells | Infrastructure | I-01va | None | M | Agent | Done |
| **I-01l** Root environment for the UK geo | Infrastructure | I-01e, I-01kc | None | M | Agent | Done |
| **I-01f** Apply the infrastructure to the three UK accounts | Infrastructure | I-01e, I-01l | None | S | Human | To do |
| **I-02** Region-to-region latency measurement | Infrastructure | I-01f, K-04, R-03 | D-14 | S | Agent | To do |
| **I-03** Failover drills on the UK clouds | Infrastructure | I-01f, T-01, C-02 | None | M | Agent | To do |
| **K-26** Forward a command for an account the cell does not own to its home cell | Ledger kernel | K-25, C-02 | D-30 | M | Agent | Done |
| **I-04** One health-checked public name for the API, answered at Cloudflare | Infrastructure | K-26 | D-30 | M | Agent | Done |
| **I-06a** A public address for the Google Cloud cell's API, read by the public name | Infrastructure | I-04 | D-30 | M | Agent | Done |
| **I-06b** A public address for the Azure cell's API, read by the public name | Infrastructure | I-06a | D-30, D-31 | M | Agent | Done |
| **I-06c** The Azure front's certificate is issued and renewed by a workflow | Infrastructure | I-06b | D-31 | M | Agent | Done |
| **I-05** Prove the public name through the loss of a whole cloud | Infrastructure | I-04, I-06b, I-06c, I-03 | D-30 | S | Agent | To do |
| **I-07** Write the runbook for standing up the UK environment | Infrastructure | I-06c | None | S | Agent | In progress |
| **GATE-1** Gate 1: stable open kernel | Gates | I-05, T-03, I-02, I-03, K-11, K-12, K-13, K-14, K-15, K-16, K-17 | None | S | Human | To do |
| **S-04** Apache-2.0 licence for the repository | Security and compliance | None | None | S | Agent | Done |
| **S-05** Publish the kernel and infrastructure to OpenLedgerKernel | Security and compliance | S-04 | None | M | Agent | Done |
| **S-07** Credentialed workflows for the public repository | Security and compliance | S-05 | D-16 | M | Agent | Done |
| **S-10** Move the Rust TLS stack to aws-lc-rs and offer hybrid ML-KEM on every link | Security and compliance | None | D-34 | M | Agent | Done |
| **S-11** Move the Postgres node image to PostgreSQL 18 on Debian 13 and offer ML-KEM | Security and compliance | S-10 | D-34 | M | Agent | Done |
| **S-12** Offer hybrid ML-KEM at each cloud's public front where the cloud supports it | Security and compliance | S-10 | D-34 | M | Agent | Done |
| **S-13** Sign the private PKI with ML-DSA | Security and compliance | S-10, S-11 | D-34 | M | Agent | Blocked |
| **S-14** Prove the API image's own Postgres link uses ML-KEM | Security and compliance | S-11 | D-34 | S | Agent | Done |
| **S-15** Move the Google provider to 7.34 or later and set post-quantum key exchange on the front | Security and compliance | S-12 | D-34 | M | Agent | Done |
| **S-16a** An Azure Front Door module with a post-quantum key exchange policy | Security and compliance | S-12 | D-35, D-36 | M | Agent | Done |
| **S-16b** Switch the Azure cell's public address to Front Door and remove the Application Gateway | Security and compliance | S-16a, S-16c, S-16d, S-16e, S-16f | D-35, D-37 | M | Agent | Done |
| **S-17** Make Europe a live environment on the live modules | Security and compliance | S-15 | None | M | Agent | Done |
| **S-16c** The renewal workflow imports the Azure certificate as a Key Vault certificate | Security and compliance | S-16a | D-31, D-35 | S | Agent | Done |
| **S-16d** The API's public listener can serve its own certificate | Security and compliance | None | D-37 | S | Agent | Done |
| **S-16e** The renewal workflow also writes the public certificate pair into the Azure API secret | Security and compliance | S-16c, S-16d | D-37 | S | Agent | Done |
| **S-16f** The API checks the Front Door id on its public listener | Security and compliance | None | D-36 | S | Agent | Done |
| **S-16g** Delete the Application Gateway module once no environment keeps one | Security and compliance | S-16b | D-35 | S | Agent | Done |
| **UI-14** Encode the posting time in the Overview and Activity reads | Basic UI | K-32 | None | S | Agent | Done |
<!-- /generated:phase-P1 -->
