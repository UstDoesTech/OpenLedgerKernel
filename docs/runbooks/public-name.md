# Putting one public name in front of the cells

Use this when you want callers, and the basic page, to use one name and never know which cloud answers (decision D-30, task I-04). A health check asks each cell's API for `/healthz`. A cell that fails is left out of the answers, so a failover shows within about the time to live plus the check's interval. The name is DNS only: every request still comes from the caller's own address, so the allow-list and the sign-in limits keep working.

## What it does not do yet

- The AWS cell has a public address (the load balancer in [Putting the AWS API and page on the internet](exposing-the-api-in-aws.md)) the Google Cloud cell has one (the next section), and so has the Azure cell (the section after it). The name answers with the cells that have one, or with any address you add by hand in `TF_VAR_additional_targets`. A cell that has no public address cannot answer the name, and the name survives the loss of a cloud only while two have one.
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

## The Azure front: Azure Front Door (S-16b)

The Azure cell is fronted by Azure Front Door (Standard), which offers the hybrid post-quantum key exchange to clients (D-35). It replaced the Application Gateway, which had none, and no gateway remains in the repository (S-16g). Front Door has no fixed address, so the public name points at its endpoint name. The API machine gets a public address that only Front Door's service tag can reach (D-36), shows the public certificate for the name (D-37), and refuses any request that does not carry this profile's id. Its firewall refuses every address that is not on your list and limits each address's rate. It costs money while it exists. Nothing here is applied by an agent: a person applies each step through the credentialed workflow.

Do these in order, after step 2 of the first section (the name's token and secrets).

1. **Name the certificate.** Add the secret `TF_VAR_front_azure_certificate_name`, the name of the Key Vault certificate. Set the same name as the variable `CERTIFICATE_SECRET_NAME` on the `renew-certificate` environment. Add the variable `API_SECRET_NAME` there too (the last part of the API secret's id, the `api` layer's `secret_ref`). Set `TF_VAR_front_domain_name` and `TF_VAR_edge_client_cidrs` if they are not set.
2. **Get the pair and the certificate in place.** Set up renewal as in the next section. Dispatch `renew-certificate` with `mode` = `renew`. Expect `certificate: renewed and written, api_secret=updated`. The vault now has the certificate, and the API secret has `public.crt` and `public.key`.
3. **Give the ranges.** Add the secret `TF_VAR_front_azure_proxy_cidrs`, a JSON list of the ranges in Microsoft's `AzureFrontDoor.Backend` service tag file (the Service Tag Discovery API or the weekly download). The API believes the forwarded client address only from these. It is required when `open_to_internet` is on, and the plan refuses without it.
4. **Make Front Door.** Add `TF_VAR_front_azure_enabled` = `true` and `TF_VAR_front_azure_certificate_ready` = `true`, plan `api` and apply. Expect a Front Door profile, its endpoint, origin group, origin, custom domain, route, firewall policy, security policy, a public address for the API machine and a network rule for Front Door's service tag. The `api` layer's output `front_azure_door` now has `address` (the endpoint name), `domain_validation_token` and `front_door_id`.
5. **Replace the API machine.** The machine reads the Front Door id and the public pair only when it boots, and it needs them to start. Replace it the way a boot-file change is made elsewhere in this runbook, and check the API answers through its own health check.
6. **Point the name at Front Door and prove it.** Plan and apply `public-name`. Expect one TXT record, `_dnsauth` on the name, and the `azure` pool pointing at the endpoint name. Front Door validates the name from that record, which can take several minutes. If the route needs the domain approved first, apply `api` again afterwards. Then check from an address on your list: `curl -i https://<name>/healthz` gives 200, and from another address gives 403.
7. **Check the key exchange group.** Run `openssl s_client -connect <name>:443 -servername <name> -groups X25519MLKEM768 </dev/null 2>/dev/null | grep -i "negotiated tls1.3 group"` with OpenSSL 3.5 or later. Expect `X25519MLKEM768`. A client without ML-KEM still connects on a classical group.

To take Front Door away, set `TF_VAR_front_azure_enabled` back to `false`, plan `api` and apply, then plan and apply `public-name`, which drops the `azure` pool and the `_dnsauth` record.

## The Azure certificate renews itself (I-06c)

The `renew-certificate` workflow asks Let's Encrypt for the certificate with certbot, proves the name with a DNS record at Cloudflare, and imports it into Key Vault as a new version of a certificate (S-16c). Azure Front Door reads Key Vault certificates, not secrets. It runs once a week and renews when 30 days or fewer are left, so a failed run has weeks to be noticed. A failed run shows as a failed workflow run.

Set it up once, before step 2 of the Azure front above:

1. **Make the identity.** Add the secret `TF_VAR_certificate_renewal_enabled` = `true`, plan and apply `identities`. Expect one resource group, one identity, one federated credential and three role assignments (the vault's two shared roles and `Key Vault Certificates Officer`). Before this, run `scripts/identity_rights_azure.sh` once, so the `infra-apply` identity may hand out that role. Its `renew_certificate_secrets` output has the client id and tenant id. If you do not run the layer by workflow, set the variable and apply it by hand.
2. **Make the environment.** In the repository settings make the environment `renew-certificate`, limited to `main`, with **No required reviewers**: a scheduled run cannot be approved, so a reviewer would stop it. Put on it these secrets: `AZURE_CLIENT_ID` and `AZURE_TENANT_ID` (from step 1), `AZURE_SUBSCRIPTION_ID`, `AZURE_KEY_VAULT_NAME` and `AZURE_KEY_VAULT_RESOURCE_GROUP` (the values `rotate-credentials` holds), `PUBLIC_NAME`, `ACME_EMAIL`, and `CLOUDFLARE_DNS_TOKEN`. And these variables: `API_SECRET_NAME` (optional, see below) and `CERTIFICATE_SECRET_NAME`, the name of the Key Vault certificate, which is the `key_vault_certificate_name` the Front Door module is given. Use a new name. Use a name that no secret in the vault has: a certificate cannot share a name with a secret.
3. **Make the Cloudflare token.** A token for this zone only, with only the permission to edit DNS records. Not the `infra-apply` token.
4. **Check.** Dispatch `renew-certificate` with `mode` = `check`. It asks the staging service for a certificate, proves the name, and saves and writes nothing. Expect one line: `certificate: check passed, nothing was saved or written`. A staging certificate is not trusted by browsers, which is why a check writes nothing.
5. **Turn renewal on.** Set the variable `CERTIFICATE_MODE` = `renew`. Dispatch the workflow once with `mode` = `renew` and expect `certificate: renewed and written`. The vault now has the certificate. Then go on to step 4 of the Azure front (`TF_VAR_front_azure_certificate_ready`).

From then on the schedule keeps it renewed. Front Door reads a new version within hours. To stop renewal, set `CERTIFICATE_MODE` back to `check`, or disable the workflow.

**The public pair in the API secret (S-16e).** Azure Front Door checks the API's certificate against public authorities, so the API's public port must show the public certificate, not the private authority's (D-37). Set the variable `API_SECRET_NAME` to the last part of the API secret's id (the `api` layer's `secret_ref`). After each run the workflow keeps the certificate chain and key from the vault's certificate in that secret as two more files, `public.crt` and `public.key`. Every other file in the secret is written back as it was, and nothing is written when the two are already there, so a quiet week makes no new version. A run that finds the secret is not a set of files stops and writes nothing. Turn it on before you set `public_certificate` on the API (S-16b), because the API then refuses to start without the two files. The API machine reads the secret again within five minutes, and the service reloads the new pair within 30 seconds after that. To check, look for `api_secret=updated` or `api_secret=unchanged` on the run's one line.

A rotation of the cells' credentials (`rotate-credentials`) writes the same secret, reading it first and keeping every file it does not own. If both run at the same moment, the later write can drop the earlier one's change. The next weekly renewal puts the pair back, and a person can dispatch it sooner.

| What you see | What it means |
| --- | --- |
| `the step certbot failed` | The authority or Cloudflare refused. Check the token's zone and permission, that `PUBLIC_NAME` is in that zone, and the authority's rate limits. Run a `check` again. |
| `the step find-certificate failed` or `the step read-secret failed` | The identity cannot read the vault, the vault's firewall was not opened, or `CERTIFICATE_SECRET_NAME` is wrong. |
| `the step read-api-secret` or `write-api-secret` failed | The identity cannot read or write secrets in the vault, `API_SECRET_NAME` is wrong, or the secret is not a set of files. |
| `the step import-certificate failed` | The identity lacks `Key Vault Certificates Officer` on the vault, or a secret of that name already exists. |
| `certificate: nothing to do, days_left=N` | More than 30 days are left. This is the normal weekly answer. |

## Taking the Azure certificate renewal away

Set `CERTIFICATE_MODE` back to `check`, so the workflow stops writing. Remove `TF_VAR_front_azure_enabled` and `TF_VAR_front_azure_certificate_ready`, plan `api` and apply, which removes Front Door and leaves the cell as it was. Then plan and apply `public-name`. The `edge` subnets stay and cost nothing. To remove the renewal identity too, remove `TF_VAR_certificate_renewal_enabled` and apply `identities`.

## Taking the name away

Set `TF_VAR_public_name` to nothing, plan the layer and apply. It destroys the load balancer, its pools and the health check and leaves nothing else. The cells and their own addresses are not touched.

## When something goes wrong

| What you see | What it means |
| --- | --- |
| The plan stops with "needs a name, the account and zone ids, and at least one cell" | A secret is missing, or the `api` layer has no front yet. Apply it first. |
| Every cell is marked down | The check cannot reach `/healthz` from Cloudflare, or the front's certificate is for another name. The check asks with the public name as its host. |
| The layer does not see the token | The secret is not set on `infra-apply`, or the layer is not named exactly `public-name`. |
