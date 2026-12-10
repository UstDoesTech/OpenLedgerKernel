# One small machine, on Flatcar Container Linux, that runs the API image next to a cell. It has a
# private address and, unless it is behind Azure Front Door, no public one, and disks encrypted with the tenant's key. Its managed
# identity may read the cell's one API secret and pull the API image, and nothing else.
module "boot" {
  source = "../../api-boot"

  name             = var.name
  cell             = var.cell
  cloud            = "azure"
  image            = var.image
  secret           = azurerm_key_vault_secret.api.versionless_id
  etcd_endpoints   = var.etcd_endpoints
  azure_tenant_id  = var.tenant_id
  migrate_database = var.migrate_database

  trusted_proxy_cidrs = var.trusted_proxy_cidrs
  public_certificate  = var.public_certificate
  front_door_id       = var.front_door_id

  # The one-off role step (K-24cda). Off by default, and then there is no such unit. The machine signs
  # in as the administrator under its own name.
  create_database_role = var.create_database_role
  administrator_secret = local.lakebase_administrator ? azurerm_key_vault_secret.administrator[0].versionless_id : (var.create_database_role ? var.name : "")

  # A Lakebase cell's second secret, made by lakebase-access-azure under this name in the same vault.
  databricks_secret = var.lakebase ? replace(azurerm_key_vault_secret.api.versionless_id, "/${azurerm_key_vault_secret.api.name}$/", local.databricks_secret_name) : ""
}

locals {
  databricks_secret_name = "${var.name}-databricks-client"

  # A Lakebase cell's administrator is a Databricks service principal, and its two files are in a secret of its
  # own, made here only while the one-off role step is on (K-24bo, D-29). Any other cell signs in as the machine.
  lakebase_administrator = var.lakebase && var.create_database_role

  # The server, from its resource id, for the one grant below. Null when the cell is not managed.
  server = var.database_resource_id == null ? null : regex("^/subscriptions/[^/]+/resourceGroups/(?P<group>[^/]+)/providers/Microsoft\\.DBforPostgreSQL/flexibleServers/(?P<name>[^/]+)$", var.database_resource_id)
}

# The secret is made with an empty placeholder and OpenTofu never sets its contents: whoever
# issues the certificates and tokens puts the values in as a new version, so they are never in
# the state.
resource "azurerm_key_vault_secret" "api" {
  name         = "${var.name}-api"
  key_vault_id = var.key_vault_id
  value        = "{}"
  tags         = var.tags

  lifecycle {
    ignore_changes = [value]
  }
}

# Made with an empty placeholder and never set by OpenTofu. A person puts the two files in as a new version
# (admin-oauth.json and admin.conn), from the administrator's credentials, which are held in GitHub secrets and
# are never in the state. With the step off there is no such secret.
resource "azurerm_key_vault_secret" "administrator" {
  count        = local.lakebase_administrator ? 1 : 0
  name         = "${var.name}-databricks-administrator"
  key_vault_id = var.key_vault_id
  value        = "{}"
  tags         = var.tags

  lifecycle {
    ignore_changes = [value]
  }
}

# Only for a cell behind Azure Front Door (S-16b). Nothing reaches it unless the API's network security group lets
# it, and that group allows Front Door's service tag and nothing from the internet at large.
resource "azurerm_public_ip" "api" {
  count = var.public_address ? 1 : 0

  name                = var.name
  location            = var.location
  resource_group_name = var.resource_group_name
  allocation_method   = "Static"
  sku                 = "Standard"
  tags                = var.tags
}

resource "azurerm_network_interface" "api" {
  name                = var.name
  location            = var.location
  resource_group_name = var.resource_group_name
  tags                = var.tags

  ip_configuration {
    name                          = "primary"
    subnet_id                     = var.subnet_id
    private_ip_address_allocation = "Dynamic" # uk-guard: ignore not a region, the IP allocation method
    public_ip_address_id          = var.public_address ? azurerm_public_ip.api[0].id : null
  }
}

resource "azurerm_linux_virtual_machine" "api" {
  name                            = var.name
  location                        = var.location
  resource_group_name             = var.resource_group_name
  size                            = var.vm_size
  zone                            = var.zone
  source_image_id                 = var.operating_system_image_id
  network_interface_ids           = [azurerm_network_interface.api.id]
  admin_username                  = "ledger"
  disable_password_authentication = true
  custom_data                     = base64encode(module.boot.ignition)
  encryption_at_host_enabled      = true
  tags                            = var.tags

  admin_ssh_key {
    username   = "ledger"
    public_key = var.administrator_ssh_public_key
  }

  identity {
    type = "SystemAssigned"
  }

  os_disk {
    caching                = "ReadWrite"
    storage_account_type   = "Premium_LRS"
    disk_encryption_set_id = var.disk_encryption_set_id
  }

  lifecycle {
    ignore_changes = [source_image_id, custom_data]
  }
}

# The machine may read the one secret, and nothing else: a custom role with one action, assigned
# on the one secret.
resource "azurerm_role_definition" "secret" {
  name        = "${var.name}-api-secret"
  scope       = var.key_vault_id
  description = "Read one secret. Nothing else."

  permissions {
    data_actions = ["Microsoft.KeyVault/vaults/secrets/getSecret/action"]
  }

  assignable_scopes = [var.key_vault_id]
}

resource "azurerm_role_assignment" "secret" {
  scope              = azurerm_key_vault_secret.api.resource_versionless_id
  role_definition_id = azurerm_role_definition.secret.role_definition_resource_id
  principal_id       = azurerm_linux_virtual_machine.api.identity[0].principal_id
}

# The same one-action role, on the administrator's secret, only while the step is on.
resource "azurerm_role_assignment" "administrator_secret" {
  count              = local.lakebase_administrator ? 1 : 0
  scope              = azurerm_key_vault_secret.administrator[0].resource_versionless_id
  role_definition_id = azurerm_role_definition.secret.role_definition_resource_id
  principal_id       = azurerm_linux_virtual_machine.api.identity[0].principal_id
}

# The machine may pull images from the registry, and nothing else there.
resource "azurerm_role_assignment" "registry" {
  scope                = var.registry_id
  role_definition_name = "AcrPull"
  principal_id         = azurerm_linux_virtual_machine.api.identity[0].principal_id
}

# The machine's own identity is an administrator of the server, and only while the one-off role step is
# on (K-24cda). A managed identity cannot make a token for another principal, so the step signs in as
# the machine itself and uses Entra's function to make the application role for the same identity's
# object id. A person switches the step on for one apply and off again, and this resource is then
# removed. With the step off there is no such administrator. The server's own administrator, set by the
# cells layer, is not touched.
resource "azurerm_postgresql_flexible_server_active_directory_administrator" "machine" {
  count = var.create_database_role && !var.lakebase ? 1 : 0

  server_name         = local.server.name
  resource_group_name = local.server.group
  tenant_id           = var.tenant_id
  object_id           = azurerm_linux_virtual_machine.api.identity[0].principal_id
  principal_name      = var.name
  principal_type      = "ServicePrincipal"
}

# A self-hosted cell's database machines may read and write this one secret, and nothing else
# here (K-19dc). A custom role with those two actions, assigned on the one secret. A managed cell
# has no such machines, so nothing is assigned.
resource "azurerm_role_definition" "database_node_secret" {
  name        = "${var.name}-api-secret-write"
  scope       = var.key_vault_id
  description = "Read and write one secret. Nothing else."

  permissions {
    data_actions = [
      "Microsoft.KeyVault/vaults/secrets/getSecret/action",
      "Microsoft.KeyVault/vaults/secrets/setSecret/action",
    ]
  }

  assignable_scopes = [var.key_vault_id]
}

resource "azurerm_role_assignment" "database_node_secret" {
  for_each = toset(var.node_identities)

  scope              = azurerm_key_vault_secret.api.resource_versionless_id
  role_definition_id = azurerm_role_definition.database_node_secret.role_definition_resource_id
  principal_id       = each.value
}
