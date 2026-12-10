# The registries layer of the Europe environment: a private repository for the etcd image in
# AWS and in Google Cloud, and what the Flatcar imports need in AWS (I-01sb) and Azure (I-01sc).
# They are made before the control plane layer so the images can be
# published first (see infra/envs/README.md). The Azure registry is made by the private access
# layer, and its repository comes into being when the image is pushed. Nothing in it is a secret.
locals {
  geo = jsondecode(file("${path.module}/../deployment.json")).geo
}

module "regions" {
  source = "../../../modules/regions"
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
    resource_group {
      # The image the import makes sits in this group but not in the state. A throw-away
      # environment may delete the group with it; any other keeps the protection.
      prevent_deletion_if_contains_resources = !local.disposable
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
data "terraform_remote_state" "private_access" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/private-access"
    region = module.regions.aws[0]
  }
}

data "google_project" "current" {}
