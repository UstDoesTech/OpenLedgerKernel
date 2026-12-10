# The Lakebase project of the Azure cell, made only when this cloud's kind is lakebase (I-01wfb, decisions D-25
# and D-26). It runs inside the workspace that the workspace-azure layer made, so the Databricks provider
# is pointed at that workspace and signs in with the account credential, which the workflow gives to a
# layer named exactly lakebase-azure and to no other (scripts/databricks_credential.py). The cells layer
# reads the project's host from this layer's state. The principal and its permission come later, in
# lakebase-access-azure, after the API machine exists. Nothing here is a secret.
locals {
  geo = jsondecode(file("${path.module}/../deployment.json")).geo
}

module "regions" {
  source = "../../../modules/regions"
  geo    = local.geo
}

module "kinds" {
  source = "../../../modules/cell-kinds"

  geo        = local.geo
  cell_kind  = var.cell_kind
  cell_kinds = var.cell_kinds
}

locals {
  enabled = module.kinds.lakebase["azure"]
}

data "terraform_remote_state" "workspace" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/workspace-azure"
    region = module.regions.aws[0]
  }
}

data "terraform_remote_state" "cell_first" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/cell-first"
    region = module.regions.aws[0]
  }
}

locals {
  workspace = data.terraform_remote_state.workspace.outputs

  # The tenant comes from the cell-first layer, as it does for the cells layer. A project's name starts
  # with a letter, which the environment's name does.
  tenant = data.terraform_remote_state.cell_first.outputs.tenant
  name   = "${local.env_name}-${trimprefix(local.tenant, "ten_")}-azure-001"
}

# The workspace's own address. A workspace-level provider, with the account credential from DATABRICKS_*.
provider "databricks" {
  host = local.workspace.workspace_url
}

# Stops with a plain message if the workspace layer has not made a workspace yet.
resource "terraform_data" "workspace" {
  count = local.enabled ? 1 : 0
  input = local.workspace.workspace_url

  lifecycle {
    precondition {
      condition     = local.workspace.workspace_url != null
      error_message = "The workspace-azure layer made no workspace. Apply it first, with this cloud's kind set to lakebase."
    }
  }
}

# Who is signed in: the administrator of the project, which is the account credential's service principal.
data "databricks_current_user" "administrator" {
  count      = local.enabled ? 1 : 0
  depends_on = [terraform_data.workspace]
}

locals {
  project = {
    administrator_application_id = one(data.databricks_current_user.administrator[*].user_name)
    private_link                 = local.workspace.private_link
    customer_managed_key         = local.workspace.customer_managed_key
  }
}

# modules/postgres refuses a Lakebase cell unless the workspace says it uses Private Link and a
# customer-managed key, so a workspace without them makes nothing here.
module "cell" {
  source = "../../../modules/postgres"
  count  = local.enabled ? 1 : 0

  name                = local.name
  tenant              = local.tenant
  cloud               = "azure"
  provider_kind       = "lakebase"
  deletion_protection = var.deletion_protection
  disposable          = local.disposable

  databricks = local.project
}
