# The private access layer of the Europe environment: private endpoints, so machines with no
# internet route can reach the container registry and the secret store. It reads the networks
# layer's outputs from that layer's state, and makes the Azure registry and Key Vault that the
# Azure module takes as inputs. Nothing in it is a secret.
locals {
  geo  = jsondecode(file("${path.module}/../deployment.json")).geo
  name = "ledger-${local.geo}"
}

module "regions" {
  source = "../../../modules/regions"
  geo    = local.geo
}

module "address_plan" {
  source = "../../../modules/address-plan"
  geo    = local.geo
}

provider "aws" {
  region = module.regions.aws[0]

  default_tags {
    tags = { ledger_environment = local.env_name }
  }
}

provider "azurerm" {
  features {
    key_vault {
      # The platform vault is purge-protected, because a customer-managed key needs that. So Down
      # soft-deletes the vault and what is in it, and the next Up recovers them by name.
      purge_soft_delete_on_destroy          = false
      purge_soft_deleted_keys_on_destroy    = false
      purge_soft_deleted_secrets_on_destroy = false
      recover_soft_deleted_key_vaults       = true
      recover_soft_deleted_keys             = true
      recover_soft_deleted_secrets          = true
    }
  }
  subscription_id = var.azure_subscription_id

  # The plan identity only reads, so it cannot register resource providers. A person registers
  # them once, by hand (see infra/envs/README.md).
  resource_provider_registrations = "none"
}

provider "google" {
  region = module.regions.gcp[0]

  default_labels = { ledger_environment = local.env_name }
}

# The state bucket is in the geo's AWS region.
data "terraform_remote_state" "network" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/network"
    region = module.regions.aws[0]
  }
}

locals {
  network = data.terraform_remote_state.network.outputs
  plan    = module.address_plan
  # The machines that reach the endpoints sit in the cell, control plane and API tiers. The API
  # machine reads its secret and pulls its image through them, so it must be listed: left out, its
  # connections to the endpoints are dropped and its service never starts.
  client_cidrs = concat(local.plan.aws.subnets["cell"], local.plan.aws.subnets["control_plane"], local.plan.aws.subnets["api"])
}

module "private_access_aws" {
  source = "../../../modules/private-access-aws"

  name           = local.name
  vpc_id         = local.network.aws.vpc_id
  region         = module.regions.aws[0]
  subnet_ids     = local.network.aws.subnet_ids["control_plane"]
  client_cidrs   = local.client_cidrs
  route_table_id = local.network.aws.route_table_id
}

# Only when a Lakebase cell in AWS needs its Databricks workspace (D-26). Otherwise nothing is made
# and the network is as it was.
module "databricks_endpoints_aws" {
  count  = var.databricks_private_link ? 1 : 0
  source = "../../../modules/databricks-endpoints-aws"

  name                     = local.name
  vpc_id                   = local.network.aws.vpc_id
  region                   = module.regions.aws[0]
  subnet_ids               = local.network.aws.subnet_ids["api"]
  client_security_group_id = local.network.aws.security_group_ids["api"]
}

module "private_access_azure" {
  source = "../../../modules/private-access-azure"

  name                = local.name
  location            = module.regions.azure[0]
  resource_group_name = local.network.azure.resource_group_name
  virtual_network_id  = local.network.azure.network_id
  subnet_id           = local.network.azure.subnet_ids["control_plane"][0]
  registry_id         = azurerm_container_registry.this.id
  key_vault_id        = azurerm_key_vault.this.id

  # The machines that use the endpoints: the cells, the API and the control plane. Each may send
  # HTTPS to the endpoints' subnets, which are in the control plane tier.
  client_groups = {
    for tier in ["cell", "api", "control_plane"] : tier => {
      network_security_group_name = local.network.azure.network_security_group_names[tier]
      cidrs                       = local.plan.azure.subnets[tier]
    }
  }
  endpoint_cidrs                       = local.plan.azure.subnets["control_plane"]
  endpoint_network_security_group_name = local.network.azure.network_security_group_names["control_plane"]
}

module "private_access_gcp" {
  source = "../../../modules/private-access-gcp"

  name       = local.name
  network_id = local.network.gcp.network_id
}
