# Putting one public name in front of the cells

Use this when you want callers, and the basic page, to use one name and never know which cloud answers (decision D-30, task I-04). A health check asks each cell's API for `/healthz`. A cell that fails is left out of the answers, so a failover shows within about the time to live plus the check's interval. The name is DNS only: every request still comes from the caller's own address, so the allow-list and the sign-in limits keep working.

## What it does not do yet

- The AWS cell has a public address (the load balancer in [Putting the AWS API and page on the internet](exposing-the-api-in-aws.md)) the Google Cloud cell has one (the next section) and so has the Azure cell (the section after it). The name answers with the cells that have one, or with any address you add by hand in `TF_VAR_additional_targets`. A cell that has no public address cannot answer the name, and the name survives the loss of a cloud only while two have one.
- A request to any cell for an account homed at another cell is sent on to its home (K-26). That is what lets one name work for every account.
- Nothing here has been run against a real Cloudflare account. The first run is yours, and the checks at the end say what to look for.

## 1. What you need

- A Cloudflare account with load balancing turned on, and a zone you control. It is a paid feature.
- The AWS front from the runbook above, applied and answering `/healthz`.

## 2. Make the token and set the secrets

1. In Cloudflare, make an API token limited to this account and this zone, with only what is needed to make a load balancer, its monitor and its pools. Check the permission names on the token screen.
2. On the `infra-apply` environment, set `CLOUDFLARE_API_TOKEN` and the three inputs in [Credentialed workflows](../credentialed-workflows.md): `TF_VAR_public_name`, `TF_VAR_cloudflare_account_id` and `TF_VAR_cloudflare_zone_id`. Leave `TF_VAR_additional_targets` out unless a cell has an address that no layer makes.

## 3. Plan and apply

1. Dispatch `infra-apply` with `layer` set to `public-name` and `action` set to `plan`. Expect one health check, one pool for each cell that has an address, and one load balancer, and nothing to change or destroy.
2. Read the plan, then dispatch it again with `action` set to `apply` and approve the environment.

## 4. Check it

1. Ask the name for `/healthz` a few times. Each answer is from a healthy cell.
2. Make a cell fail its check, for example by stopping its API service, and wait for the interval and the time to live. The name stops answering with that cell. Start it again and it returns.
3. Make a transfer through the name for an account homed at another cell. It succeeds, and the reply is the home cell's.
4. Record what you saw, with times and no addresses, for I-05.

## The Google Cloud front (I-06a)

The Google Cloud cell gets its own load balancer, on the same name. It takes HTTPS on 443 only, with a certificate Google issues and renews. Cloud Armor refuses every address that is not on your list and limits each address to 300 requests in 5 minutes. The API is told Google's ranges and the front's own address, so each caller keeps its own sign-in limit. It costs money while it exists, so it is off until you turn it on. It uses the same name, ranges and `open_to_internet` switch as the AWS front.

It is made in two steps, because a certificate can only be issued once its name is proved.

1. Add the secret `TF_VAR_front_gcp_enabled` = `true` (and `TF_VAR_front_domain_name` and `TF_VAR_edge_client_cidrs` if they are not set). Dispatch `infra-apply` with `layer` set to `api` and `action` set to `plan`. Expect new resources only: an address, a DNS authorisation, a certificate. If the plan shows the API machine replaced, that is the trusted ranges reaching it: it is expected once, and the machine takes them only when replaced. Apply it.
2. The `api` layer's `front_gcp` output holds `certificate_validation_record`: a CNAME name and a value. In Cloudflare add that CNAME, **DNS only**, without the zone's own suffix in the name. Wait until the certificate is `ACTIVE` (the console, under Certificate Manager).
3. Add `TF_VAR_front_gcp_certificate_validated` = `true`, plan and apply `api` again. Expect the load balancer, its rules, the firewall rule and the security policy. Do not turn on `open_to_internet` until the machine has been replaced, or every caller counts as one address.
4. Plan and apply `public-name`. The pool for `gcp` appears, with the address the `api` layer printed. Nothing is typed by hand.

Check it as above, and check that a caller outside your list gets 403.

## Taking the Google Cloud front away

Remove `TF_VAR_front_gcp_enabled` (and `TF_VAR_front_gcp_certificate_validated`), plan `api` and apply. It destroys the load balancer, its rules, the security policy, the certificate and the address, and leaves the cell as it was. Then plan and apply `public-name`, which drops the `gcp` pool.

## The Azure front (I-06b)

The Azure cell gets its own Application Gateway with a web application firewall, on the same name. It takes HTTPS on 443 only, with a certificate it reads from a Key Vault secret. Its firewall blocks every address that is not on your list and limits each address to 300 requests in 5 minutes. The API is told the edge subnets are its proxy, so each caller keeps its own sign-in limit. It costs money while it exists, so it is off until you turn it on. It uses the same name, ranges and `open_to_internet` switch as the other fronts.

The certificate renews by itself (decision D-31). A workflow writes it to the secret (task I-06c, not built yet). Until then you put a first certificate in by hand: a base-64 PFX with no password, as a new version of the secret named in the `api` layer's `front_azure` output.

The gateway checks the API machine's certificate, which Azure does not skip. So it needs the public certificate of the authority that signed it, and the name on the machine's certificate. Both come from whoever runs the authority.

1. Plan and apply `network`. Expect three new `edge` subnets and one network security group for them, and nothing changed or destroyed.
2. Add the secrets `TF_VAR_front_azure_enabled` = `true`, `TF_VAR_front_azure_backend_root_certificate` (the PEM) and, if the machine's certificate is not for its address, `TF_VAR_front_azure_backend_host_name`. Also `TF_VAR_front_domain_name` and `TF_VAR_edge_client_cidrs` if they are not set. Plan and apply `api`. Expect a secret, an identity and a role assignment only, and the Azure API machine replaced once, because it takes the trusted ranges only on a new machine.
3. Put the certificate in the secret.
4. Add `TF_VAR_front_azure_certificate_ready` = `true`, plan and apply `api` again. Expect the gateway, its address, the firewall policy and the network rules. Do not turn on `open_to_internet` until the machine has been replaced.
5. Plan and apply `public-name`. The pool for `azure` appears, with the address the `api` layer printed.

Check it as above, and check that a caller outside your list gets 403. Look at the gateway's backend health: if it says the certificate does not match, the server name or the authority's certificate is wrong.

## Taking the Azure front away

Remove `TF_VAR_front_azure_enabled` and `TF_VAR_front_azure_certificate_ready`, plan `api` and apply. It destroys the gateway, its firewall policy, its address, its rules, its identity and the secret, and leaves the cell as it was. Then plan and apply `public-name`, which drops the `azure` pool. The `edge` subnets stay, and cost nothing.

## Taking the name away

Set `TF_VAR_public_name` to nothing, plan the layer and apply. It destroys the load balancer, its pools and the health check and leaves nothing else. The cells and their own addresses are not touched.

## When something goes wrong

| What you see | What it means |
| --- | --- |
| The plan stops with "needs a name, the account and zone ids, and at least one cell" | A secret is missing, or the `api` layer has no front yet. Apply it first. |
| Every cell is marked down | The check cannot reach `/healthz` from Cloudflare, or the front's certificate is for another name. The check asks with the public name as its host. |
| The layer does not see the token | The secret is not set on `infra-apply`, or the layer is not named exactly `public-name`. |
