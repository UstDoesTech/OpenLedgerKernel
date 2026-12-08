# Putting one public name in front of the cells

Use this when you want callers, and the basic page, to use one name and never know which cloud answers (decision D-30, task I-04). A health check asks each cell's API for `/healthz`. A cell that fails is left out of the answers, so a failover shows within about the time to live plus the check's interval. The name is DNS only: every request still comes from the caller's own address, so the allow-list and the sign-in limits keep working.

## What it does not do yet

- Only the AWS cell has a public address today (the load balancer in [Putting the AWS API and page on the internet](exposing-the-api-in-aws.md)). Azure and Google Cloud have none. Until each has one, the name answers with the cells that do, or with any address you add by hand in `TF_VAR_additional_targets`. A cell that has no public address cannot answer the name.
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

## Taking the name away

Set `TF_VAR_public_name` to nothing, plan the layer and apply. It destroys the load balancer, its pools and the health check and leaves nothing else. The cells and their own addresses are not touched.

## When something goes wrong

| What you see | What it means |
| --- | --- |
| The plan stops with "needs a name, the account and zone ids, and at least one cell" | A secret is missing, or the `api` layer has no front yet. Apply it first. |
| Every cell is marked down | The check cannot reach `/healthz` from Cloudflare, or the front's certificate is for another name. The check asks with the public name as its host. |
| The layer does not see the token | The secret is not set on `infra-apply`, or the layer is not named exactly `public-name`. |
