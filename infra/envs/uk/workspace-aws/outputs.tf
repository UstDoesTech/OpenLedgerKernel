output "workspace_id" {
  description = "The workspace's id in the Databricks account."
  value       = module.workspace.workspace_id
}

output "workspace_url" {
  description = "The workspace's address. It resolves privately once the endpoints' private DNS is on."
  value       = module.workspace.workspace_url
}

output "private_link" {
  description = "True when the workspace has Private Link with public access off. The Lakebase cell refuses a workspace that does not say so."
  value       = module.workspace.private_link
}

output "customer_managed_key" {
  description = "True when the workspace's managed services data uses a customer-managed key. The Lakebase cell refuses a workspace that does not say so."
  value       = module.workspace.customer_managed_key
}
