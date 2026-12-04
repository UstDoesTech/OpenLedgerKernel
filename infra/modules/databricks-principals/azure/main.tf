# The Databricks identity of one Azure Lakebase cell's API machine (I-01we, decisions D-24 and D-26): a service
# principal in the cell's workspace, a federation policy that trusts the machine's managed identity and
# nothing else. Permission on the cell's project is modules/databricks-project-access, which runs against
# the workspace. The machine signs in by federation
# of its own identity, so no client secret is made and none is stored. A cell that does not run Lakebase
# makes none of this.
# The Databricks identity of one Azure Lakebase cell's API machine (I-01we, decisions D-24 and D-26): a service
# principal in the cell's workspace, a federation policy that trusts the machine's managed identity and
# nothing else, and permission to connect to this cell's project only. No client secret is made when the
# account allows federation. When it does not, the module makes one and keeps it in a Key Vault secret of
# its own that only the machine's identity may read, never as an output or a value. A cell that does not
# run Lakebase makes none of this.

locals {
  # Everything here is made only for a cell that runs Lakebase.
  on = var.enabled ? 1 : 0
}

# One service principal for this cell. It is a plain user of this cell's workspace: no
# administrator role in the workspace or the account, and no group membership.
resource "databricks_service_principal" "cell" {
  count        = local.on
  display_name = var.name
  active       = true
}

resource "databricks_mws_permission_assignment" "cell" {
  count        = local.on
  workspace_id = var.workspace_id
  principal_id = databricks_service_principal.cell[0].id
  permissions  = ["USER"]
}

# The policy trusts one issuer (this tenant's Entra ID) and one subject: this cell's API machine's
# managed identity. Nothing else may sign in as the principal.
resource "databricks_service_principal_federation_policy" "machine" {
  count                = local.on
  service_principal_id = databricks_service_principal.cell[0].id
  policy_id            = "machine-identity"
  description          = "The ${var.name} API machine's managed identity, and nothing else."

  oidc_policy = {
    issuer    = "https://login.microsoftonline.com/${var.tenant_id}/v2.0"
    audiences = [var.federation_audience]
    subject   = var.machine_principal_id
  }

  lifecycle {
    precondition {
      condition     = var.federation_audience != ""
      error_message = "federation_audience must be set."
    }
  }
}
