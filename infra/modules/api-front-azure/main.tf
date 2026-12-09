# An Application Gateway with a web application firewall in front of one cell's API (D-30, I-06b). It
# takes HTTPS on 443 only, on a name the owner gives, with a certificate it reads from a Key Vault secret
# that the renewal workflow keeps filled (D-31, I-06c). It passes traffic to the API machine over HTTPS on
# the API's own port and checks /healthz. The firewall refuses every address that is not on the owner's
# list and limits each address's rate.
#
# It is made in two steps, because the gateway cannot be made until the secret holds a certificate. With
# certificate_ready false it makes the secret and the identity that may read it. With it true, after the
# workflow has filled the secret, it makes everything else.
#
# The gateway checks the machine's certificate against the authority's certificate, which is stricter than
# the AWS and Google Cloud fronts, because Azure's gateway does not skip that check unless it is asked to.
locals {
  tags = merge(var.tags, { managed_by = "opentofu", component = "api-front" })
  live = var.certificate_ready ? 1 : 0

  # Names inside the gateway.
  frontend_ip   = "public"
  frontend_port = "https"
  backend_pool  = "api"
  http_settings = "api"
  probe         = "healthz"
  listener      = "https"
  rule          = "api"
  rewrite       = "client-address"

  # The firewall's rate window.
  rate_window = var.rate_window_seconds == 60 ? "OneMin" : "FiveMins"
}

# The certificate goes in here, as a new version, from the renewal workflow. OpenTofu never sets its
# contents, so the certificate and its key are never in the state.
resource "azurerm_key_vault_secret" "certificate" {
  name         = "${var.name}-certificate"
  key_vault_id = var.key_vault_id
  value        = "e30="
  tags         = local.tags

  lifecycle {
    ignore_changes = [value]
  }
}

resource "azurerm_user_assigned_identity" "gateway" {
  name                = var.name
  location            = var.location
  resource_group_name = var.resource_group_name
  tags                = local.tags
}

# The gateway's identity may read this one secret and nothing else. The scope is the secret's own Azure
# resource id, which is the vault's id with the secret's name after it.
resource "azurerm_role_assignment" "certificate" {
  scope                = "${var.key_vault_id}/secrets/${azurerm_key_vault_secret.certificate.name}"
  role_definition_name = "Key Vault Secrets User"
  principal_id         = azurerm_user_assigned_identity.gateway.principal_id
}

resource "azurerm_public_ip" "this" {
  count = local.live

  name                = var.name
  location            = var.location
  resource_group_name = var.resource_group_name
  allocation_method   = "Static"
  sku                 = "Standard"
  zones               = ["1", "2", "3"]
  tags                = local.tags
}

# The edge group is default-deny both ways. These are the only rules it gets. The gateway needs the
# internet for its own management and for the vault, so the edge tier has no rule that denies it.
resource "azurerm_network_security_rule" "clients" {
  count = local.live

  name                         = "allow-clients-in"
  resource_group_name          = var.resource_group_name
  network_security_group_name  = var.edge_network_security_group_name
  priority                     = 100
  direction                    = "Inbound"
  access                       = "Allow"
  protocol                     = "Tcp"
  source_port_range            = "*"
  destination_port_range       = "443"
  source_address_prefix        = var.open_to_internet ? "Internet" : null
  source_address_prefixes      = var.open_to_internet ? null : var.client_cidrs
  destination_address_prefixes = var.edge_subnet_cidrs
}

resource "azurerm_network_security_rule" "gateway_manager" {
  count = local.live

  name                        = "allow-gateway-manager-in"
  resource_group_name         = var.resource_group_name
  network_security_group_name = var.edge_network_security_group_name
  priority                    = 110
  direction                   = "Inbound"
  access                      = "Allow"
  protocol                    = "Tcp"
  source_port_range           = "*"
  destination_port_range      = "65200-65535"
  source_address_prefix       = "GatewayManager"
  destination_address_prefix  = "*"
}

resource "azurerm_network_security_rule" "azure_load_balancer" {
  count = local.live

  name                        = "allow-azure-load-balancer-in"
  resource_group_name         = var.resource_group_name
  network_security_group_name = var.edge_network_security_group_name
  priority                    = 120
  direction                   = "Inbound"
  access                      = "Allow"
  protocol                    = "*"
  source_port_range           = "*"
  destination_port_range      = "*"
  source_address_prefix       = "AzureLoadBalancer"
  destination_address_prefix  = "*"
}

resource "azurerm_network_security_rule" "to_api" {
  count = local.live

  name                         = "allow-api-out"
  resource_group_name          = var.resource_group_name
  network_security_group_name  = var.edge_network_security_group_name
  priority                     = 100
  direction                    = "Outbound"
  access                       = "Allow"
  protocol                     = "Tcp"
  source_port_range            = "*"
  destination_port_range       = tostring(var.api_port)
  source_address_prefixes      = var.edge_subnet_cidrs
  destination_address_prefixes = var.api_subnet_cidrs
}

resource "azurerm_network_security_rule" "to_internet" {
  count = local.live

  name                        = "allow-management-out"
  resource_group_name         = var.resource_group_name
  network_security_group_name = var.edge_network_security_group_name
  priority                    = 110
  direction                   = "Outbound"
  access                      = "Allow"
  protocol                    = "Tcp"
  source_port_range           = "*"
  destination_port_ranges     = ["80", "443"]
  source_address_prefix       = "*"
  destination_address_prefix  = "Internet"
}

resource "azurerm_network_security_rule" "to_vault" {
  count = local.live

  name                        = "allow-vault-out"
  resource_group_name         = var.resource_group_name
  network_security_group_name = var.edge_network_security_group_name
  priority                    = 120
  direction                   = "Outbound"
  access                      = "Allow"
  protocol                    = "Tcp"
  source_port_range           = "*"
  destination_port_range      = "443"
  source_address_prefix       = "*"
  destination_address_prefix  = "VirtualNetwork"
}

resource "azurerm_network_security_rule" "from_edge" {
  count = local.live

  name                         = "allow-edge-in"
  resource_group_name          = var.resource_group_name
  network_security_group_name  = var.api_network_security_group_name
  priority                     = 150
  direction                    = "Inbound"
  access                       = "Allow"
  protocol                     = "Tcp"
  source_port_range            = "*"
  destination_port_range       = tostring(var.api_port)
  source_address_prefixes      = var.edge_subnet_cidrs
  destination_address_prefixes = var.api_subnet_cidrs
}

# The firewall. A request from an address that is not allowed is blocked, and so is an address that goes
# over the rate limit. The managed rules are the platform's, and the request body is not logged.
resource "azurerm_web_application_firewall_policy" "this" {
  count = local.live

  name                = var.name
  location            = var.location
  resource_group_name = var.resource_group_name
  tags                = local.tags

  policy_settings {
    enabled = true
    mode    = "Prevention"
  }

  # Blocks every address that is not on the list. With no list, and no switch, it blocks every request.
  dynamic "custom_rules" {
    for_each = var.open_to_internet ? [] : [1]

    content {
      name      = "BlockUnlisted"
      priority  = 10
      rule_type = "MatchRule"
      action    = "Block"

      dynamic "match_conditions" {
        for_each = length(var.client_cidrs) > 0 ? [1] : []

        content {
          operator           = "IPMatch"
          negation_condition = true
          match_values       = var.client_cidrs

          match_variables {
            variable_name = "RemoteAddr"
          }
        }
      }

      dynamic "match_conditions" {
        for_each = length(var.client_cidrs) > 0 ? [] : [1]

        content {
          operator     = "Contains"
          match_values = ["/"]

          match_variables {
            variable_name = "RequestUri"
          }
        }
      }
    }
  }

  custom_rules {
    name                 = "LimitEachAddress"
    priority             = 20
    rule_type            = "RateLimitRule"
    action               = "Block"
    rate_limit_duration  = local.rate_window
    rate_limit_threshold = var.rate_limit
    group_rate_limit_by  = "ClientAddr"

    match_conditions {
      operator     = "Contains"
      match_values = ["/"]

      match_variables {
        variable_name = "RequestUri"
      }
    }
  }

  managed_rules {
    managed_rule_set {
      type    = "OWASP"
      version = "3.2"
    }
  }
}

resource "azurerm_application_gateway" "this" {
  count = local.live

  name                = var.name
  location            = var.location
  resource_group_name = var.resource_group_name
  zones               = ["1", "2", "3"]
  firewall_policy_id  = azurerm_web_application_firewall_policy.this[0].id
  tags                = local.tags

  sku {
    name = "WAF_v2"
    tier = "WAF_v2"
  }

  autoscale_configuration {
    min_capacity = 1
    max_capacity = 2
  }

  identity {
    type         = "UserAssigned"
    identity_ids = [azurerm_user_assigned_identity.gateway.id]
  }

  gateway_ip_configuration {
    name      = "edge"
    subnet_id = var.edge_subnet_id
  }

  frontend_ip_configuration {
    name                 = local.frontend_ip
    public_ip_address_id = azurerm_public_ip.this[0].id
  }

  # 443 only. There is no port 80, so nothing is served, or redirected, in the clear.
  frontend_port {
    name = local.frontend_port
    port = 443
  }

  # The versionless id, so the gateway picks up each new version the workflow writes.
  ssl_certificate {
    name                = "public"
    key_vault_secret_id = azurerm_key_vault_secret.certificate.versionless_id
  }

  # TLS 1.2 is the floor.
  #
  # NOT post-quantum. Checked 2026-12-09: Application Gateway has no hybrid key exchange group in any
  # predefined or custom TLS policy, so this front offers classical key exchange only. Azure Front Door
  # has one (a TLS key exchange policy, generally available November 2026), but this module is an
  # Application Gateway and moving it is a design change, not a policy setting. See docs/design.md.
  ssl_policy {
    policy_type = "Predefined"
    policy_name = "AppGwSslPolicy20220101S"
  }

  http_listener {
    name                           = local.listener
    frontend_ip_configuration_name = local.frontend_ip
    frontend_port_name             = local.frontend_port
    protocol                       = "Https"
    ssl_certificate_name           = "public"
    host_name                      = var.domain_name
  }

  backend_address_pool {
    name         = local.backend_pool
    ip_addresses = [var.api_address]
  }

  trusted_root_certificate {
    name = "api-authority"
    data = var.backend_root_certificate
  }

  # The service answers /healthz only when the cell is ready, so a cell that is draining or not ready
  # takes no traffic.
  probe {
    name                                      = local.probe
    protocol                                  = "Https"
    path                                      = "/healthz"
    port                                      = var.api_port
    interval                                  = 15
    timeout                                   = 5
    unhealthy_threshold                       = 2
    pick_host_name_from_backend_http_settings = true

    match {
      status_code = ["200"]
    }
  }

  backend_http_settings {
    name                                = local.http_settings
    protocol                            = "Https"
    port                                = var.api_port
    cookie_based_affinity               = "Disabled"
    request_timeout                     = 30
    probe_name                          = local.probe
    host_name                           = var.backend_host_name == "" ? null : var.backend_host_name
    pick_host_name_from_backend_address = var.backend_host_name == ""
    trusted_root_certificate_names      = ["api-authority"]
  }

  # The gateway adds the caller's address with its port ("203.0.113.9:51234"), which the service cannot
  # read. This variable is the same header without the port.
  rewrite_rule_set {
    name = local.rewrite

    rewrite_rule {
      name          = "client-address-without-port"
      rule_sequence = 100

      request_header_configuration {
        header_name  = "X-Forwarded-For"
        header_value = "{var_add_x_forwarded_for_proxy}"
      }
    }
  }

  request_routing_rule {
    name                       = local.rule
    priority                   = 100
    rule_type                  = "Basic"
    http_listener_name         = local.listener
    backend_address_pool_name  = local.backend_pool
    backend_http_settings_name = local.http_settings
    rewrite_rule_set_name      = local.rewrite
  }

  lifecycle {
    precondition {
      condition     = var.backend_root_certificate != ""
      error_message = "The gateway checks the API machine's certificate, so it needs the authority's public certificate. Give backend_root_certificate."
    }
  }

  depends_on = [azurerm_role_assignment.certificate]
}
