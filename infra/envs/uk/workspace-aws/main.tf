# The Databricks workspace for the AWS cell's Lakebase, in this environment's AWS region, with Private
# Link and a customer-managed key (I-01wi, decisions D-25 and D-26). It reads the endpoint ids that the
# private-access layer makes when its databricks_private_link variable is true, and registers them with
# the Databricks account in the workspace module. Nothing here is a secret. The layer's name is exactly
# workspace-aws, because scripts/databricks_credential.py gives the Databricks account credential to
# that name and to no other layer.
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
  enabled = module.kinds.lakebase["aws"]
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
  endpoint_ids = data.terraform_remote_state.private_access.outputs.databricks_endpoint_ids
}

# Stops with a plain message, before the workspace module's own checks, if the private-access layer
# made no endpoints. A module call cannot hold a precondition, so a resource does.
resource "terraform_data" "endpoints" {
  count = local.enabled ? 1 : 0
  input = local.endpoint_ids

  lifecycle {
    precondition {
      condition     = local.endpoint_ids != null
      error_message = "The private-access layer made no Databricks endpoints. Apply it with databricks_private_link set to true (TF_VAR_databricks_private_link) first."
    }
  }
}

module "workspace" {
  source = "../../../modules/databricks-workspace-aws"
  count  = local.enabled ? 1 : 0

  name             = "${var.workspace_name}-${local.env_name}"
  region           = module.regions.aws[0]
  account_id       = var.databricks_account_id
  owner_email      = var.owner_email
  vpc_endpoint_ids = terraform_data.endpoints[0].output
  disposable       = local.disposable
  tags             = { ledger_environment = local.env_name }
}
