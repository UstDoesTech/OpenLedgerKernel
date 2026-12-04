# The Databricks identity of one Azure Lakebase cell's API machine (I-01we, decisions D-24 and D-26): a service
# principal in the cell's workspace, a federation policy that trusts the machine's managed identity and
# nothing else. Permission on the cell's project is modules/databricks-project-access, which runs against
# the workspace. The machine signs in by federation
# of its own identity, so no client secret is made when the account allows that. When it does not, the module
# makes one (decision D-28) and keeps it in a secret of its own that only the machine may read, never as an
# output or a value. A cell that does not run Lakebase
# makes none of this.
# The Databricks identity of one Azure Lakebase cell's API machine (I-01we, decisions D-24 and D-26): a service
# principal in the cell's workspace, a federation policy that trusts the machine's managed identity and
# nothing else, and permission to connect to this cell's project only. No client secret is made when the
# account allows federation. When it does not, the module makes one and keeps it in a Key Vault secret of
# its own that only the machine's identity may read, never as an output or a value. A cell that does not
# run Lakebase makes none of this.

locals {
  # Everything here is made only for a cell that runs Lakebase. The federation policy is made when the
  # account allows the machine's own identity to sign in. Otherwise the cell gets a client secret (D-28).
  on        = var.enabled ? 1 : 0
  federated = var.enabled && var.federation_allowed
  secret    = var.enabled && !var.federation_allowed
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
  count                = local.federated ? 1 : 0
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

# The fallback (decision D-28), made only when federation is not allowed. The client secret goes straight
# into a Key Vault secret of its own, which only the machine's identity may read. It is in OpenTofu's
# state, which is the one exception to the rule that no secret is. It is not an output, and nothing else
# uses it.
resource "databricks_service_principal_secret" "fallback" {
  count                = local.secret ? 1 : 0
  service_principal_id = databricks_service_principal.cell[0].id
}

resource "azurerm_key_vault_secret" "client" {
  count        = local.secret ? 1 : 0
  name         = var.secret_name
  key_vault_id = var.key_vault_id
  # One entry, the file the service reads: the machine writes it as db-oauth.json (K-24bd).
  value = jsonencode({
    "db-oauth.json" = jsonencode({
      workspace     = var.workspace_url
      client_id     = databricks_service_principal.cell[0].application_id
      client_secret = databricks_service_principal_secret.fallback[0].secret
      endpoint      = var.endpoint
    })
  })
  tags = var.tags

  lifecycle {
    precondition {
      condition     = startswith(var.workspace_url, "https://") && var.endpoint != ""
      error_message = "A client secret needs workspace_url (an https address) and endpoint."
    }
  }
}

resource "azurerm_role_assignment" "client" {
  count              = local.secret ? 1 : 0
  scope              = azurerm_key_vault_secret.client[0].resource_versionless_id
  role_definition_id = var.machine_secret_role_definition_id
  principal_id       = var.machine_principal_id
}
