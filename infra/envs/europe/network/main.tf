# The networks layer of the Europe environment: the regions, the address plan and the three
# private networks. Nothing in it is a secret. Each cloud signs in through the federated
# identity the infra-apply workflow sets up, and the Google Cloud project comes from that
# identity (GOOGLE_CLOUD_PROJECT).
module "regions" {
  source = "../../../frozen-europe/modules/regions"
  geo    = local.geo
}

module "address_plan" {
  source = "../../../frozen-europe/modules/address-plan"
  geo    = local.geo
}

locals {
  geo  = jsondecode(file("${path.module}/../deployment.json")).geo
  name = "ledger-${local.geo}"
}

provider "aws" {
  region = module.regions.aws[0]

  default_tags {
    tags = { ledger_environment = local.env_name }
  }
}

provider "azurerm" {
  features {}
  subscription_id = var.azure_subscription_id

  # The plan identity only reads, so it cannot register resource providers. A person registers
  # them once, by hand (see infra/envs/README.md).
  resource_provider_registrations = "none"

  # Reading the flow-log storage account's queue settings is a data-plane call. By default the
  # provider makes it with an account key, which needs the listKeys permission (so a read-only
  # identity gets 403). With this it signs in with Microsoft Entra ID instead, which needs a
  # data-plane reader role on the account (see docs/credentialed-workflows.md).
  storage_use_azuread = true
}

provider "google" {
  region = module.regions.gcp[0]

  default_labels = { ledger_environment = local.env_name }
}

module "network_aws" {
  source = "../../../frozen-europe/modules/network-aws"

  name   = local.name
  region = module.regions.aws[0]
  plan   = module.address_plan.aws
}

module "network_azure" {
  source = "../../../frozen-europe/modules/network-azure"

  name     = local.name
  location = module.regions.azure[0]
  plan     = module.address_plan.azure
  tags     = { ledger_environment = local.env_name }
}

module "network_gcp" {
  source = "../../../frozen-europe/modules/network-gcp"

  name   = local.name
  region = module.regions.gcp[0]
  plan   = module.address_plan.gcp
}
