# One public name for the API, answered at Cloudflare with the healthy cells (decision D-30, I-04). It comes after
# the api layer, which makes the AWS cell's load balancer, and it makes nothing until a person sets a name. The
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
  front = data.terraform_remote_state.api.outputs.front

  # The cells that have a public address: the AWS cell's load balancer, once it exists, and any a person adds.
  targets = merge(
    local.front == null ? {} : { "aws" = local.front.load_balancer_dns_name },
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
}
