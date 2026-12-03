# An Azure Databricks workspace for a Lakebase cell, reached only over Private Link and encrypted
# with a customer-managed key (decision D-26, docs/lakebase-fit.md). Azure's Private Link needs a
# Premium workspace injected into a virtual network of its own, and a customer-managed key is not
# allowed on a serverless workspace, so this is the classic kind. Lakebase itself runs in
# Databricks' own compute, not in this network.
#
# The simplified deployment: one private endpoint for the workspace (user to workspace and compute
# plane to control plane) and one for performance-intensive services (the Postgres connection), both in
# a subnet of the workspace network. That subnet has a network policy and a security group that let
# only the API tier in, on the ports in ../../flows.json. The workspace network is peered with the
# platform network that the API machines are on.
#
# Account-level parts (the owner's administrator role) use the Databricks provider that the credentialed
# workflow signs in (S-08). No credential is a variable or a value here.
locals {
  endpoint_file = jsondecode(file("${path.module}/../../databricks_privatelink.json"))
  flow_file     = jsondecode(file("${path.module}/../../flows.json"))
  all_ports     = merge(local.flow_file.ports, local.flow_file.endpoint_ports)

  service_direct = try(local.endpoint_file.azure[var.location].service_direct, null)
  tags           = merge(var.tags, { managed_by = "opentofu" })

  # Three /26 subnets in the workspace's /24.
  host_cidr      = cidrsubnet(var.workspace_cidr, 2, 0)
  container_cidr = cidrsubnet(var.workspace_cidr, 2, 1)
  endpoint_cidr  = cidrsubnet(var.workspace_cidr, 2, 2)

  # The one allowed flow into each endpoint, numbered so each rule has its own priority.
  endpoint_flows = { for index, flow in local.flow_file.endpoint_flows : flow.name => merge(flow, { index = index, port = local.all_ports[flow.port] }) }

  delegation_actions = [
    "Microsoft.Network/virtualNetworks/subnets/join/action",
    "Microsoft.Network/virtualNetworks/subnets/prepareNetworkPolicies/action",
    "Microsoft.Network/virtualNetworks/subnets/unprepareNetworkPolicies/action",
  ]
}

resource "terraform_data" "region_check" {
  lifecycle {
    precondition {
      condition     = local.service_direct != null
      error_message = "infra/databricks_privatelink.json has no performance-intensive Private Link service for this region, so a Lakebase workspace is refused here."
    }
  }
}

# ---- The workspace's own network ---------------------------------------------------------

resource "azurerm_virtual_network" "workspace" {
  name                = "${var.name}-databricks"
  location            = var.location
  resource_group_name = var.resource_group_name
  address_space       = [var.workspace_cidr]
  tags                = local.tags
}

# The two groups keep no rules of their own. With "NoAzureDatabricksRules" Databricks needs none,
# because the compute plane reaches the control plane over the private endpoint.
resource "azurerm_network_security_group" "workspace" {
  name                = "${var.name}-databricks-workspace"
  location            = var.location
  resource_group_name = var.resource_group_name
  tags                = local.tags
}

resource "azurerm_subnet" "host" {
  name                            = "databricks-host"
  resource_group_name             = var.resource_group_name
  virtual_network_name            = azurerm_virtual_network.workspace.name
  address_prefixes                = [local.host_cidr]
  default_outbound_access_enabled = false

  delegation {
    name = "databricks"

    service_delegation {
      name    = "Microsoft.Databricks/workspaces"
      actions = local.delegation_actions
    }
  }
}

resource "azurerm_subnet" "container" {
  name                            = "databricks-container"
  resource_group_name             = var.resource_group_name
  virtual_network_name            = azurerm_virtual_network.workspace.name
  address_prefixes                = [local.container_cidr]
  default_outbound_access_enabled = false

  delegation {
    name = "databricks"

    service_delegation {
      name    = "Microsoft.Databricks/workspaces"
      actions = local.delegation_actions
    }
  }
}

resource "azurerm_subnet_network_security_group_association" "host" {
  subnet_id                 = azurerm_subnet.host.id
  network_security_group_id = azurerm_network_security_group.workspace.id
}

resource "azurerm_subnet_network_security_group_association" "container" {
  subnet_id                 = azurerm_subnet.container.id
  network_security_group_id = azurerm_network_security_group.workspace.id
}

# The endpoints' subnet. The network policy is on, so that the security group below applies to the
# endpoints. Databricks tests with it off, so a person checks the connection after the first apply.
resource "azurerm_subnet" "endpoints" {
  name                              = "databricks-endpoints"
  resource_group_name               = var.resource_group_name
  virtual_network_name              = azurerm_virtual_network.workspace.name
  address_prefixes                  = [local.endpoint_cidr]
  default_outbound_access_enabled   = false
  private_endpoint_network_policies = "Enabled"
}

resource "azurerm_network_security_group" "endpoints" {
  name                = "${var.name}-databricks-endpoints"
  location            = var.location
  resource_group_name = var.resource_group_name
  tags                = local.tags
}

resource "azurerm_subnet_network_security_group_association" "endpoints" {
  subnet_id                 = azurerm_subnet.endpoints.id
  network_security_group_id = azurerm_network_security_group.endpoints.id
}

# One rule for each flow in flows.json: from the API tier, on that flow's port. Then everything
# else inbound is refused, ahead of Azure's own rule that lets the whole virtual network in.
resource "azurerm_network_security_rule" "allow_flow" {
  for_each = local.endpoint_flows

  name                        = each.key
  resource_group_name         = var.resource_group_name
  network_security_group_name = azurerm_network_security_group.endpoints.name
  priority                    = 100 + each.value.index
  direction                   = "Inbound"
  access                      = "Allow"
  protocol                    = "Tcp"
  source_address_prefixes     = var.client_cidrs
  source_port_range           = "*"
  destination_address_prefix  = local.endpoint_cidr
  destination_port_range      = tostring(each.value.port)
}

resource "azurerm_network_security_rule" "deny_the_rest" {
  name                        = "deny-all-other-inbound"
  resource_group_name         = var.resource_group_name
  network_security_group_name = azurerm_network_security_group.endpoints.name
  priority                    = 4000
  direction                   = "Inbound"
  access                      = "Deny"
  protocol                    = "*"
  source_address_prefix       = "*"
  source_port_range           = "*"
  destination_address_prefix  = "*"
  destination_port_range      = "*"
}

# ---- Peering with the platform network ---------------------------------------------------

resource "azurerm_virtual_network_peering" "to_platform" {
  name                         = "${var.name}-databricks-to-platform"
  resource_group_name          = var.resource_group_name
  virtual_network_name         = azurerm_virtual_network.workspace.name
  remote_virtual_network_id    = var.platform_network.id
  allow_virtual_network_access = true
  allow_forwarded_traffic      = false
  allow_gateway_transit        = false
  use_remote_gateways          = false
}

resource "azurerm_virtual_network_peering" "from_platform" {
  name                         = "${var.name}-platform-to-databricks"
  resource_group_name          = var.platform_network.resource_group_name
  virtual_network_name         = var.platform_network.name
  remote_virtual_network_id    = azurerm_virtual_network.workspace.id
  allow_virtual_network_access = true
  allow_forwarded_traffic      = false
  allow_gateway_transit        = false
  use_remote_gateways          = false
}

# ---- The key -------------------------------------------------------------------------------

resource "azurerm_key_vault_key" "workspace" {
  name         = "${var.name}-databricks-workspace"
  key_vault_id = var.key_vault_id
  key_type     = "RSA"
  key_size     = 3072
  key_opts     = ["wrapKey", "unwrapKey"]
  tags         = local.tags
}

# The one role Databricks needs on the key, and only on the key.
resource "azurerm_role_assignment" "databricks_uses_key" {
  scope                = azurerm_key_vault_key.workspace.resource_versionless_id
  role_definition_name = "Key Vault Crypto Service Encryption User"
  principal_id         = var.databricks_application_object_id
  principal_type       = "ServicePrincipal"
}

# ---- The workspace -------------------------------------------------------------------------

resource "azurerm_databricks_workspace" "this" {
  name                                  = var.name
  location                              = var.location
  resource_group_name                   = var.resource_group_name
  sku                                   = "premium"
  public_network_access_enabled         = false
  network_security_group_rules_required = "NoAzureDatabricksRules"
  customer_managed_key_enabled          = true
  managed_services_cmk_key_vault_key_id = azurerm_key_vault_key.workspace.versionless_id
  tags                                  = local.tags

  custom_parameters {
    virtual_network_id                                   = azurerm_virtual_network.workspace.id
    public_subnet_name                                   = azurerm_subnet.host.name
    private_subnet_name                                  = azurerm_subnet.container.name
    public_subnet_network_security_group_association_id  = azurerm_subnet_network_security_group_association.host.id
    private_subnet_network_security_group_association_id = azurerm_subnet_network_security_group_association.container.id
    no_public_ip                                         = true
  }

  lifecycle {
    precondition {
      condition     = local.service_direct != null
      error_message = "The workspace is refused: this region has no performance-intensive Private Link service."
    }
  }

  depends_on = [azurerm_role_assignment.databricks_uses_key, terraform_data.region_check]
}

# ---- Private Link --------------------------------------------------------------------------

resource "azurerm_private_dns_zone" "databricks" {
  name                = "privatelink.azuredatabricks.net"
  resource_group_name = var.resource_group_name
  tags                = local.tags
}

resource "azurerm_private_dns_zone_virtual_network_link" "workspace" {
  name                  = "${var.name}-databricks"
  resource_group_name   = var.resource_group_name
  private_dns_zone_name = azurerm_private_dns_zone.databricks.name
  virtual_network_id    = azurerm_virtual_network.workspace.id
  tags                  = local.tags
}

resource "azurerm_private_dns_zone_virtual_network_link" "platform" {
  name                  = "${var.name}-platform"
  resource_group_name   = var.resource_group_name
  private_dns_zone_name = azurerm_private_dns_zone.databricks.name
  virtual_network_id    = var.platform_network.id
  tags                  = local.tags
}

# The workspace endpoint: the REST API and the user interface for the API machine, and the compute
# plane's route to the control plane.
resource "azurerm_private_endpoint" "workspace" {
  name                = "${var.name}-databricks-ui-api"
  location            = var.location
  resource_group_name = var.resource_group_name
  subnet_id           = azurerm_subnet.endpoints.id
  tags                = local.tags

  private_service_connection {
    name                           = "databricks-ui-api"
    private_connection_resource_id = azurerm_databricks_workspace.this.id
    subresource_names              = ["databricks_ui_api"]
    is_manual_connection           = false
  }

  private_dns_zone_group {
    name                 = "databricks"
    private_dns_zone_ids = [azurerm_private_dns_zone.databricks.id]
  }
}

# The endpoint for performance-intensive services, which carries the Postgres connection. Its target is
# Databricks' regional service, not the workspace, so Azure cannot write its DNS record. This
# module writes it. The endpoint then has to be registered in the account console, which has no
# resource in the provider yet (see the follow-ups of I-01wd).
resource "azurerm_private_endpoint" "service_direct" {
  name                = "${var.name}-databricks-service-direct"
  location            = var.location
  resource_group_name = var.resource_group_name
  subnet_id           = azurerm_subnet.endpoints.id
  tags                = local.tags

  private_service_connection {
    name                           = "databricks-service-direct"
    private_connection_resource_id = local.service_direct
    subresource_names              = ["service_direct"]
    is_manual_connection           = true
    request_message                = "Lakebase for ${var.name}"
  }

  depends_on = [terraform_data.region_check]
}

resource "azurerm_private_dns_a_record" "service_direct" {
  name                = "${var.location}.service-direct"
  zone_name           = azurerm_private_dns_zone.databricks.name
  resource_group_name = var.resource_group_name
  ttl                 = 300
  records             = [azurerm_private_endpoint.service_direct.private_service_connection[0].private_ip_address]
}

# ---- The owner ----------------------------------------------------------------------------

# The account owner administers the workspace. The user already exists in the account.
data "databricks_user" "owner" {
  user_name = var.owner_email
}

resource "databricks_mws_permission_assignment" "owner" {
  workspace_id = azurerm_databricks_workspace.this.workspace_id
  principal_id = data.databricks_user.owner.id
  permissions  = ["ADMIN"]
}
