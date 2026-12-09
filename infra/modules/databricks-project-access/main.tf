# Permission for one cell's service principal to connect to that cell's Lakebase project, and to no other
# (I-01we). It runs against the cell's workspace, so the layer gives this module the workspace-level
# Databricks provider; the principal itself is made at the account level, in modules/databricks-principals.
# The resource replaces the project's access list, so the managers are named and kept.
locals {
  on = var.enabled ? 1 : 0
}

resource "databricks_permissions" "project" {
  count                 = local.on
  database_project_name = var.project_id

  dynamic "access_control" {
    for_each = var.project_managers
    content {
      user_name              = access_control.value.user_name
      service_principal_name = access_control.value.service_principal_name
      permission_level       = "CAN_MANAGE"
    }
  }

  access_control {
    service_principal_name = var.application_id
    permission_level       = "CAN_USE"
  }

  lifecycle {
    precondition {
      condition     = var.application_id != null && var.application_id != ""
      error_message = "A Lakebase cell needs its service principal's application id."
    }
  }
}
