# The Databricks workspace for the Azure cell's Lakebase, in this environment's Azure region, with
# Private Link and a customer-managed key (I-01wj, decisions D-25 and D-26). It reads the networks
# layer (the platform network and its resource group) and the private-access layer (the Key Vault
# that holds the key), and makes the workspace from the workspace module. Nothing here is a secret.
# The layer's name is exactly workspace-azure, because scripts/databricks_credential.py gives the
# Databricks account credential to that name and to no other layer.
locals {
  geo = jsondecode(file("${path.module}/../deployment.json")).geo
}

module "regions" {
  source = "../../../modules/regions"
  geo    = local.geo
}

module "address_plan" {
  source = "../../../modules/address-plan"
  geo    = local.geo
}

provider "azurerm" {
  features {
    key_vault {
      # The platform vault is purge-protected, because a customer-managed key needs that. So Down
      # soft-deletes the key, and the next Up recovers it by name.
      purge_soft_delete_on_destroy          = false
      purge_soft_deleted_keys_on_destroy    = false
      purge_soft_deleted_secrets_on_destroy = false
      recover_soft_deleted_key_vaults       = true
      recover_soft_deleted_keys             = true
      recover_soft_deleted_secrets          = true
    }
  }
  subscription_id = var.azure_subscription_id

  # A run does not register resource providers. A person registers them once, by hand (see
  # infra/envs/README.md).
  resource_provider_registrations = "none"
}

# The account console. The host, client id and secret come from DATABRICKS_* variables that the
# workflow sets for this layer alone; only the account id is configuration.
provider "databricks" {
  account_id = var.databricks_account_id
}

# Whether this environment runs a Lakebase cell in this cloud. The kind comes from the one rule in
# modules/cell-kinds, which the cells layer uses too, so they cannot disagree. A cloud that is not
# Lakebase gets no workspace.
module "kinds" {
  source = "../../../modules/cell-kinds"

  geo        = local.geo
  cell_kind  = var.cell_kind
  cell_kinds = var.cell_kinds
}

locals {
  enabled = module.kinds.lakebase["azure"]
}

data "terraform_remote_state" "network" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/network"
    region = module.regions.aws[0]
  }
}

data "terraform_remote_state" "private_access" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/private-access"
    region = module.regions.aws[0]
  }
}

locals {
  network = data.terraform_remote_state.network.outputs.azure
}

module "workspace" {
  source = "../../../modules/databricks-workspace-azure"
  count  = local.enabled ? 1 : 0

  name                = "${var.workspace_name}-${local.env_name}"
  location            = module.regions.azure[0]
  resource_group_name = local.network.resource_group_name
  owner_email         = var.owner_email
  workspace_cidr      = var.workspace_cidr

  platform_network = {
    id                  = local.network.network_id
    name                = local.network.network_name
    resource_group_name = local.network.resource_group_name
  }

  # Only the API tier's subnets may reach the endpoints.
  client_cidrs = module.address_plan.azure.subnets["api"]

  key_vault_id                     = data.terraform_remote_state.private_access.outputs.azure_key_vault_id
  databricks_application_object_id = var.databricks_application_object_id
  # The Azure workspace has no deletion window to shorten: its key sits in the purge-protected platform
  # vault. So the flag is only recorded, as a tag, where a person counting leftovers can see it.
  tags = { ledger_environment = local.env_name, ledger_disposable = tostring(local.disposable) }
}
