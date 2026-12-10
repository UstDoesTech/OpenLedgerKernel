# One public name for the API, answered with the healthy cells (D-30, I-04). A health check asks each cell's API
# for /healthz, a cell that fails it is left out of the answers, and the answers carry a short time to live, so a
# failover shows within about that time. The name is DNS only (proxied = false): every request still arrives
# from the caller's own address, so the allow-list and the sign-in limits see it. Cloudflare's load balancing
# must be turned on for the account. Nothing here is a secret: the provider's credential arrives as an
# environment variable from the workflow (scripts/cloudflare_credential.py), never as a variable.
locals {
  on    = var.enabled ? 1 : 0
  cells = var.enabled ? var.targets : {}
  names = sort(keys(local.cells))
}

resource "cloudflare_load_balancer_monitor" "api" {
  count = local.on

  account_id     = var.account_id
  description    = "Each cell's API answers its health path"
  type           = "https"
  method         = "GET"
  path           = var.health_path
  expected_codes = "200"
  interval       = var.interval
  timeout        = var.timeout
  retries        = var.retries
  allow_insecure = false

  header = {
    Host = [var.name]
  }

  lifecycle {
    precondition {
      condition     = var.name != "" && var.account_id != "" && var.zone_id != "" && length(var.targets) > 0
      error_message = "The public name needs a name, the account and zone ids, and at least one cell with a public address."
    }
  }
}

# One pool for each cell, so that a cell is left out as a whole.
resource "cloudflare_load_balancer_pool" "cell" {
  for_each = local.cells

  account_id = var.account_id
  name       = replace("${var.name}-${each.key}", ".", "-")
  monitor    = cloudflare_load_balancer_monitor.api[0].id

  origins = [{
    name    = each.key
    address = each.value
    enabled = true
  }]
}

resource "cloudflare_load_balancer" "api" {
  count = local.on

  zone_id         = var.zone_id
  name            = var.name
  description     = "One name for the ledger API, answered with the healthy cells"
  proxied         = false
  ttl             = var.ttl
  steering_policy = var.steering_policy
  default_pools   = [for cell in local.names : cloudflare_load_balancer_pool.cell[cell].id]
  fallback_pool   = cloudflare_load_balancer_pool.cell[local.names[0]].id
}

# Proves the name to Azure Front Door, which will not serve a custom domain until it sees this record. It sits
# beside the load balancer's name and does not change what the name answers.
resource "cloudflare_dns_record" "frontdoor_validation" {
  count = local.on == 1 && var.frontdoor_validation_token != "" ? 1 : 0

  zone_id = var.zone_id
  name    = "_dnsauth.${var.name}"
  type    = "TXT"
  content = "\"${var.frontdoor_validation_token}\""
  ttl     = 60
  comment = "Proves the name to Azure Front Door (S-16b)"
}
