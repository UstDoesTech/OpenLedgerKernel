output "workspace_id" {
  description = "The workspace's numeric id in the Databricks account."
  value       = azurerm_databricks_workspace.this.workspace_id
}

output "workspace_url" {
  description = "The workspace's address. It resolves privately, through the DNS zone this module makes."
  value       = azurerm_databricks_workspace.this.workspace_url
}

output "private_link" {
  description = "True when public access is off and both private endpoints are made. The Lakebase cell reads this and refuses a workspace that does not say so (I-01wfb)."
  value       = !azurerm_databricks_workspace.this.public_network_access_enabled && azurerm_private_endpoint.workspace.id != "" && azurerm_private_endpoint.service_direct.id != ""
}

output "customer_managed_key" {
  description = "True when the workspace's managed services data is encrypted with a customer-managed key. The Lakebase cell reads this and refuses a workspace that does not say so (I-01wfb)."
  value       = azurerm_databricks_workspace.this.customer_managed_key_enabled && azurerm_databricks_workspace.this.managed_services_cmk_key_vault_key_id != null
}

output "key_id" {
  description = "The key that encrypts the workspace's managed services data."
  value       = azurerm_key_vault_key.workspace.id
}

output "service_direct_endpoint_id" {
  description = "The endpoint for performance-intensive services. A person registers it in the Databricks account console."
  value       = azurerm_private_endpoint.service_direct.id
}
