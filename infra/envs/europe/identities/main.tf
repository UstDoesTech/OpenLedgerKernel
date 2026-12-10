# The identities the rotate-credentials workflow signs in as, one in each cloud, made here so no
# person makes them by hand (decision D-18). Each trusts only the repository's rotate-credentials
# environment, and each may do only what infra/rotation-identity.json lists, on the resources of this
# environment's API secrets and authority. Nothing here is a secret: the layer's outputs are
# identifiers that a person enters, as the environment's secrets, in GitHub, which OpenTofu cannot
# do (docs/credentialed-workflows.md).
locals {
  geo      = jsondecode(file("${path.module}/../deployment.json")).geo
  identity = jsondecode(file("${path.module}/../../../rotation-identity.json"))

  subject_prefix = var.oidc_subject_prefix == "" ? "repo:${local.identity.repository}" : var.oidc_subject_prefix

  plan_store        = regex("^s3://(?P<bucket>[a-z0-9.-]+)/?(?P<prefix>[A-Za-z0-9._/-]*)$", var.plan_store)
  plan_store_prefix = trim(local.plan_store.prefix, "/")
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
  features {}
  subscription_id = var.azure_subscription_id

  # A run does not register resource providers. A person registers them once, by hand (see
  # infra/envs/README.md).
  resource_provider_registrations = "none"
}

provider "google" {
  region = module.regions.gcp[0]

  default_labels = { ledger_environment = local.env_name }
}

data "terraform_remote_state" "private_access" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/private-access"
    region = module.regions.aws[0]
  }
}

data "terraform_remote_state" "cells" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/cells"
    region = module.regions.aws[0]
  }
}

data "terraform_remote_state" "api" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/api"
    region = module.regions.aws[0]
  }
}

data "terraform_remote_state" "authority" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/authority"
    region = module.regions.aws[0]
  }
}

# The etcd members, when the environment has them (K-18c). The rotation writes each member's
# certificates, so it is given a write on those secrets and the use of their key, and read of the
# layer's state to learn them.
data "terraform_remote_state" "control_plane" {
  count   = var.control_plane ? 1 : 0
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/control-plane"
    region = module.regions.aws[0]
  }
}

locals {
  apis  = data.terraform_remote_state.api.outputs.apis
  cells = data.terraform_remote_state.cells.outputs.cells

  members        = try(data.terraform_remote_state.control_plane[0].outputs.members, [])
  member_secrets = try(data.terraform_remote_state.control_plane[0].outputs.certificate_secrets, {})
}

module "aws" {
  source = "../../../modules/rotation-identity/aws"

  name                      = local.identity.name
  environment               = local.identity.environment
  subject_prefix            = local.subject_prefix
  authority_key_arn         = data.terraform_remote_state.authority.outputs.key_id
  authority_certificate_arn = data.terraform_remote_state.authority.outputs.certificate_secret
  api_secret_arn            = local.apis["aws"].secret_ref
  encryption_arn            = var.encryption_arn
  state_encryption_arn      = var.state_encryption_arn
  plan_store_encryption_arn = var.plan_store_encryption_arn
  state_bucket              = var.state_bucket
  state_keys                = concat(["${local.geo}/api", "${local.geo}/authority", "${local.geo}/cells"], var.control_plane ? ["${local.geo}/control-plane"] : [])
  node_secret_arns          = [for n in try(local.cells["aws"].nodes, []) : n.secret_ref]
  member_secret_arns        = [for m in local.members : local.member_secrets[m.name] if m.cloud == "aws"]
  member_encryption_arn     = try(data.terraform_remote_state.control_plane[0].outputs.aws_kms_key_arn, "")
  plan_store_bucket         = local.plan_store.bucket
  plan_store_prefix         = local.plan_store_prefix
}

module "azure" {
  source = "../../../modules/rotation-identity/azure"

  name           = local.identity.name
  location       = module.regions.azure[0]
  environment    = local.identity.environment
  subject_prefix = local.subject_prefix
  vault_id       = data.terraform_remote_state.private_access.outputs.azure_key_vault_id
  tags           = { ledger_environment = local.env_name }
}

# The identity the renew-certificate workflow signs in as in Azure (D-31, I-06c). Made only when a person turns
# it on. It is the same kind of identity as the rotation one, trusts only the repository's renew-certificate
# environment, and has the same two roles on the platform vault (the vault's firewall, and secrets), and a
# third, Key Vault Certificates Officer, so it can import the certificate Front Door reads (S-16c). It holds
# no other right. It exists apart from the rotation identity so that neither environment can sign in as the other.
module "azure_renewal" {
  source = "../../../modules/rotation-identity/azure"
  count  = var.certificate_renewal_enabled ? 1 : 0

  name              = "renew-certificate"
  location          = module.regions.azure[0]
  environment       = "renew-certificate"
  subject_prefix    = local.subject_prefix
  vault_id          = data.terraform_remote_state.private_access.outputs.azure_key_vault_id
  extra_vault_roles = ["Key Vault Certificates Officer"]
  tags              = { ledger_environment = local.env_name }
}

module "gcp" {
  source = "../../../modules/rotation-identity/gcp"

  name                   = local.identity.name
  environment            = local.identity.environment
  workload_identity_pool = var.workload_identity_pool
  api_secret_id          = local.apis["gcp"].secret_ref
  node_secret_ids        = [for n in try(local.cells["gcp"].nodes, []) : n.secret_ref]
  member_secret_ids      = [for m in local.members : local.member_secrets[m.name] if m.cloud == "gcp"]
}
