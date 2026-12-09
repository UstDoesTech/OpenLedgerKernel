output "workspace_id" {
  description = "The workspace's id in the Databricks account."
  value       = databricks_mws_workspaces.this.workspace_id
}

output "workspace_url" {
  description = "The workspace's address. It resolves privately once the endpoints' private DNS is on."
  value       = databricks_mws_workspaces.this.workspace_url
}

output "private_link" {
  description = "True when the workspace has a private access setting with public access off. The Lakebase cell reads this and refuses a workspace that does not say so (I-01wfb)."
  value       = databricks_mws_workspaces.this.private_access_settings_id != null && !databricks_mws_private_access_settings.this.public_access_enabled
}

output "customer_managed_key" {
  description = "True when the workspace's managed services data is encrypted with a customer-managed key. The Lakebase cell reads this and refuses a workspace that does not say so (I-01wfb)."
  value       = databricks_mws_workspaces.this.managed_services_customer_managed_key_id != null
}

output "kms_key_arn" {
  description = "The key that encrypts the workspace's managed services data."
  value       = aws_kms_key.workspace.arn
}
