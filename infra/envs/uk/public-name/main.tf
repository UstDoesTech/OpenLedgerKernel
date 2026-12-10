# One public name for the API, answered at Cloudflare with the healthy cells (decision D-30, I-04). It comes after
# the api layer, which makes the cells' load balancers, and it makes nothing until a person sets a name. The
# provider's credential, an API token, reaches this layer only, as CLOUDFLARE_API_TOKEN, from the workflow through
# scripts/cloudflare_credential.py. It is never a variable, never in state and never an output. The addresses of
# the cells are not secrets but are kept out of outputs and logs all the same.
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

# The token is read from CLOUDFLARE_API_TOKEN. Nothing is configured here.
provider "cloudflare" {}

data "terraform_remote_state" "api" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/api"
    region = module.regions.aws[0]
  }
}

locals {
  outputs = data.terraform_remote_state.api.outputs

  # The api layer's outputs, read here so no address is typed by hand. A cell's front is null until a person
  # turns it on and its address is empty until its certificate is validated, and neither makes a target.
  front       = try(local.outputs.front, null)
  front_gcp   = try(local.outputs.front_gcp, null)
  front_azure = try(local.outputs.front_azure, null)

  # Azure Front Door has no fixed address, so the pool points at its endpoint name. While the old gateway
  # still stands the name keeps answering with it until Front Door has an endpoint, so the answers have no gap.
  front_azure_door = try(local.outputs.front_azure_door, null)
  azure_door       = local.front_azure_door == null ? "" : local.front_azure_door.address
  azure_gateway    = local.front_azure == null ? "" : local.front_azure.address

  from_api = {
    "aws"   = local.front == null ? "" : local.front.load_balancer_dns_name
    "gcp"   = local.front_gcp == null ? "" : local.front_gcp.address
    "azure" = local.azure_door != "" ? local.azure_door : local.azure_gateway
  }

  # The cells that have a public address, and any a person adds.
  targets = merge(
    { for cell, address in local.from_api : cell => address if address != "" },
    var.additional_targets,
  )
}

module "name" {
  source = "../../../modules/public-name"

  enabled    = var.public_name != ""
  account_id = var.cloudflare_account_id
  zone_id    = var.cloudflare_zone_id
  name       = var.public_name
  targets    = local.targets

  frontdoor_validation_token = local.front_azure_door == null ? "" : local.front_azure_door.domain_validation_token
}
