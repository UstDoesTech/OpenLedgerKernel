# The Databricks principal of the Azure cell's API machine and its permission on the cell's Lakebase project, made only
# when this cloud's kind is lakebase (I-01wfd, decisions D-24, D-26 and D-28). It comes after the api layer, because
# the principal trusts the machine's identity, which the api layer makes. The principal is made at the account
# (modules/databricks-principals), the permission inside the workspace (modules/databricks-project-access), so
# there are two Databricks providers. Both sign in with the account credential, which the workflow gives to a
# layer named exactly lakebase-access-azure and to no other (scripts/databricks_credential.py). The principal's
# Postgres role is K-24bj. Nothing here is a secret, and no credential is an output.
locals {
  geo = jsondecode(file("${path.module}/../deployment.json")).geo
}

module "regions" {
  source = "../../../modules/regions"
  geo    = local.geo
}

provider "azurerm" {
  features {}
  subscription_id = var.azure_subscription_id

  # A run does not register resource providers. A person registers them once, by hand (see
  # infra/envs/README.md).
  resource_provider_registrations = "none"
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

data "terraform_remote_state" "lakebase" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/lakebase-azure"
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

data "terraform_remote_state" "private_access" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/private-access"
    region = module.regions.aws[0]
  }
}

locals {
  workspace      = data.terraform_remote_state.workspace.outputs
  lakebase       = data.terraform_remote_state.lakebase.outputs
  private_access = data.terraform_remote_state.private_access.outputs

  # The machine's identity, from the api layer. Null for a cloud that does not run Lakebase.
  machine = data.terraform_remote_state.api.outputs.machines["azure"]
}

# The account console, where the principal is made. The host, client id and secret come from DATABRICKS_*
# variables that the workflow sets for this layer alone; only the account id is configuration.
provider "databricks" {
  alias      = "account"
  account_id = var.databricks_account_id
}

# The cell's own workspace, where the permission is made. The same account credential signs in.
provider "databricks" {
  alias = "workspace"
  host  = local.workspace.workspace_url
}

# Stops with a plain message if the layers this one stands on made nothing. A module call may not use depends_on
# (tests/test_no_module_depends_on.py), so this is a check and not an ordering: the layers are applied in order.
resource "terraform_data" "ready" {
  count = local.enabled ? 1 : 0
  input = local.lakebase.project_id

  lifecycle {
    precondition {
      condition     = local.workspace.workspace_id != null && local.lakebase.project_id != null
      error_message = "The workspace-azure and lakebase-azure layers made no workspace or project. Apply them first, with this cloud's kind set to lakebase."
    }
  }
}

module "principal" {
  source = "../../../modules/databricks-principals/azure"

  providers = {
    databricks = databricks.account
  }

  enabled                           = local.enabled
  name                              = "${local.env_name}-azure-api"
  workspace_id                      = coalesce(local.workspace.workspace_id, "none")
  secret_name                       = local.machine.databricks_secret_name
  workspace_url                     = coalesce(local.workspace.workspace_url, "none")
  endpoint                          = "projects/${coalesce(local.lakebase.project_id, "none")}/branches/production/endpoints/primary"
  federation_allowed                = var.federation_allowed
  machine_principal_id              = local.machine.principal_id
  tenant_id                         = local.machine.tenant_id
  machine_secret_role_definition_id = local.machine.secret_role_definition_id
  federation_audience               = var.federation_audience
  key_vault_id                      = local.private_access.azure_key_vault_id
  tags                              = { ledger_environment = local.env_name, ledger_disposable = tostring(local.disposable) }
}

module "access" {
  source = "../../../modules/databricks-project-access"

  providers = {
    databricks = databricks.workspace
  }

  enabled          = local.enabled
  project_id       = coalesce(local.lakebase.project_id, "none")
  application_id   = module.principal.application_id
  project_managers = var.project_managers
}
