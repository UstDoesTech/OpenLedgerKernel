# Azure Front Door (Standard) in front of one cell's API (D-35, D-36, S-16a). It takes HTTPS on 443 only,
# on a name the owner gives, with a certificate it reads from a Key Vault certificate that the renewal
# workflow keeps filled (D-31, I-06c, S-16c). It sends traffic to the API machine over HTTPS on the API's
# own port and checks /healthz. A firewall refuses every address that is not on the owner's list and
# limits each address's rate. It replaces the Application Gateway module (api-front-azure), which has no
# post-quantum key exchange.
#
# The custom domain offers the hybrid group X25519MLKEM768 first, with classical groups kept for clients
# that cannot use it. Hybrid groups need TLS 1.3, so TLS 1.2 clients get a classical group. Checked
# 2026-12-10 against the Front Door TLS key exchange policy page and the Microsoft.Cdn 2026-07-01 API. The
# azurerm provider has no argument for the policy, so azapi sets it. That covers the client-to-Front Door
# link only: Front Door opens its own connection to the API.
#
# It is made in two steps, because Front Door cannot read a certificate that is not there yet. With
# certificate_ready false it makes nothing. With it true, after the workflow has put the certificate in
# the vault, it makes everything.
locals {
  tags = merge(var.tags, { managed_by = "opentofu", component = "api-front" })
  live = var.certificate_ready ? 1 : 0

  # Hybrid post-quantum first, then classical groups, so TLS 1.2 clients and clients without ML-KEM still connect.
  key_exchange_groups = ["X25519MLKEM768", "SecP256r1MLKEM768", "prime256v1", "secp384r1"]

  origin_host_header = var.origin_host_header == "" ? var.origin_host_name : var.origin_host_header
  rate_window        = var.rate_window_seconds == 60 ? 1 : 5
  endpoint_name      = var.name
}

resource "azurerm_cdn_frontdoor_profile" "this" {
  count = local.live

  name                = var.name
  resource_group_name = var.resource_group_name
  sku_name            = "Standard_AzureFrontDoor"
  tags                = local.tags

  identity {
    type = "SystemAssigned"
  }
}

# Front Door's identity may read this one certificate and nothing else.
resource "azurerm_role_assignment" "certificate" {
  count = local.live

  scope                = "${var.key_vault_id}/secrets/${var.key_vault_certificate_name}"
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_cdn_frontdoor_profile.this[0].identity[0].principal_id
}

resource "azurerm_cdn_frontdoor_secret" "certificate" {
  count = local.live

  name                     = "${var.name}-certificate"
  cdn_frontdoor_profile_id = azurerm_cdn_frontdoor_profile.this[0].id

  secret {
    customer_certificate {
      key_vault_certificate_id = var.key_vault_certificate_id
    }
  }

  depends_on = [azurerm_role_assignment.certificate]
}

resource "azurerm_cdn_frontdoor_endpoint" "this" {
  count = local.live

  name                     = local.endpoint_name
  cdn_frontdoor_profile_id = azurerm_cdn_frontdoor_profile.this[0].id
  tags                     = local.tags
}

resource "azurerm_cdn_frontdoor_origin_group" "api" {
  count = local.live

  name                     = "api"
  cdn_frontdoor_profile_id = azurerm_cdn_frontdoor_profile.this[0].id

  load_balancing {}

  health_probe {
    protocol            = "Https"
    request_type        = "GET"
    path                = "/healthz"
    interval_in_seconds = 30
  }
}

resource "azurerm_cdn_frontdoor_origin" "api" {
  count = local.live

  name                           = "api"
  cdn_frontdoor_origin_group_id  = azurerm_cdn_frontdoor_origin_group.api[0].id
  enabled                        = true
  host_name                      = var.origin_host_name
  origin_host_header             = local.origin_host_header
  https_port                     = var.api_port
  http_port                      = 80
  certificate_name_check_enabled = var.origin_certificate_name_check
}

resource "azurerm_cdn_frontdoor_custom_domain" "this" {
  count = local.live

  name                     = var.name
  cdn_frontdoor_profile_id = azurerm_cdn_frontdoor_profile.this[0].id
  host_name                = var.domain_name

  tls {
    certificate_type        = "CustomerCertificate"
    minimum_tls_version     = "TLS12"
    cdn_frontdoor_secret_id = azurerm_cdn_frontdoor_secret.certificate[0].id
  }
}

# The key exchange policy. azurerm cannot set it, so the Microsoft.Cdn API does, on the domain above.
resource "azapi_update_resource" "key_exchange" {
  count = local.live

  type        = "Microsoft.Cdn/profiles/customDomains@2026-07-01"
  resource_id = azurerm_cdn_frontdoor_custom_domain.this[0].id

  body = {
    properties = {
      tlsSettings = {
        certificateType      = "CustomerCertificate"
        minimumTlsVersion    = "TLS12"
        serverTlsGroupPolicy = "Custom"
        serverTlsGroups      = local.key_exchange_groups

        secret = {
          id = azurerm_cdn_frontdoor_secret.certificate[0].id
        }
      }
    }
  }
}

# 443 only. The route takes HTTPS and nothing else, sends to the origin over HTTPS only, and is not linked
# to the endpoint's own azurefd.net name, so nothing is served on a name the firewall does not cover.
resource "azurerm_cdn_frontdoor_route" "api" {
  count = local.live

  name                            = "api"
  cdn_frontdoor_endpoint_id       = azurerm_cdn_frontdoor_endpoint.this[0].id
  cdn_frontdoor_origin_group_id   = azurerm_cdn_frontdoor_origin_group.api[0].id
  cdn_frontdoor_origin_ids        = [azurerm_cdn_frontdoor_origin.api[0].id]
  cdn_frontdoor_custom_domain_ids = [azurerm_cdn_frontdoor_custom_domain.this[0].id]
  supported_protocols             = ["Https"]
  patterns_to_match               = ["/*"]
  forwarding_protocol             = "HttpsOnly"
  https_redirect_enabled          = false
  link_to_default_domain          = false

  depends_on = [azapi_update_resource.key_exchange]
}

# Only Front Door's own service tag may reach the API's port. The API also checks the Front Door id header.
resource "azurerm_network_security_rule" "from_front_door" {
  count = local.live

  name                         = "allow-front-door-in"
  resource_group_name          = var.resource_group_name
  network_security_group_name  = var.api_network_security_group_name
  priority                     = 150
  direction                    = "Inbound"
  access                       = "Allow"
  protocol                     = "Tcp"
  source_port_range            = "*"
  destination_port_range       = tostring(var.api_port)
  source_address_prefix        = "AzureFrontDoor.Backend"
  destination_address_prefixes = var.api_subnet_cidrs
}

# The firewall. A request from an address that is not allowed is blocked, and so is an address that goes
# over the rate limit.
resource "azurerm_cdn_frontdoor_firewall_policy" "this" {
  count = local.live

  name                = replace(var.name, "-", "")
  resource_group_name = var.resource_group_name
  sku_name            = azurerm_cdn_frontdoor_profile.this[0].sku_name
  enabled             = true
  mode                = "Prevention"
  tags                = local.tags

  # Blocks every address that is not on the list. With no list, and no switch, it blocks every request.
  dynamic "custom_rule" {
    for_each = var.open_to_internet ? [] : [1]

    content {
      name     = "BlockUnlisted"
      enabled  = true
      priority = 10
      type     = "MatchRule"
      action   = "Block"

      dynamic "match_condition" {
        for_each = length(var.client_cidrs) > 0 ? [1] : []

        content {
          match_variable     = "RemoteAddr"
          operator           = "IPMatch"
          negation_condition = true
          match_values       = var.client_cidrs
        }
      }

      dynamic "match_condition" {
        for_each = length(var.client_cidrs) > 0 ? [] : [1]

        content {
          match_variable = "RequestUri"
          operator       = "Contains"
          match_values   = ["/"]
        }
      }
    }
  }

  custom_rule {
    name                           = "LimitEachAddress"
    enabled                        = true
    priority                       = 20
    type                           = "RateLimitRule"
    action                         = "Block"
    rate_limit_duration_in_minutes = local.rate_window
    rate_limit_threshold           = var.rate_limit

    match_condition {
      match_variable = "RequestUri"
      operator       = "Contains"
      match_values   = ["/"]
    }
  }
}

resource "azurerm_cdn_frontdoor_security_policy" "this" {
  count = local.live

  name                     = var.name
  cdn_frontdoor_profile_id = azurerm_cdn_frontdoor_profile.this[0].id

  security_policies {
    firewall {
      cdn_frontdoor_firewall_policy_id = azurerm_cdn_frontdoor_firewall_policy.this[0].id

      association {
        patterns_to_match = ["/*"]

        domain {
          cdn_frontdoor_domain_id = azurerm_cdn_frontdoor_custom_domain.this[0].id
        }
      }
    }
  }
}
