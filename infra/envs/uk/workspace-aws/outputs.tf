output "workspace_id" {
  description = "The workspace's id in the Databricks account. Null when the cloud's cell is not Lakebase."
  value       = one(module.workspace[*].workspace_id)
}

output "workspace_url" {
  description = "The workspace's address. It resolves privately once the endpoints' private DNS is on."
  value       = one(module.workspace[*].workspace_url)
}

output "private_link" {
  description = "True when the workspace has Private Link with public access off. The Lakebase cell refuses a workspace that does not say so."
  value       = one(module.workspace[*].private_link) == true
}

output "customer_managed_key" {
  description = "True when the workspace's managed services data uses a customer-managed key. The Lakebase cell refuses a workspace that does not say so."
  value       = one(module.workspace[*].customer_managed_key) == true
}
