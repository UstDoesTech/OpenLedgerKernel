output "kind" {
  description = "The kind of this cloud's cell. This layer makes a project only for lakebase."
  value       = module.kinds.kinds["azure"]
}

output "host" {
  description = "The project's primary endpoint, a private host name. The cells layer gives it to the layers after it. Null when this cloud's cell is not Lakebase."
  value       = one(module.cell[*].host)
}

output "port" {
  description = "The endpoint's port. Null when this cloud's cell is not Lakebase."
  value       = one(module.cell[*].port)
}

output "secret_ref" {
  description = "The service principal that administers the project, as a reference. There is no password: it signs in with an OAuth token. Null when this cloud's cell is not Lakebase."
  value       = one(module.cell[*].secret_ref)
}

output "project_id" {
  description = "The Lakebase project's id, which lakebase-access-azure gives one principal permission on. Null when this cloud's cell is not Lakebase."
  value       = local.enabled ? local.name : null
}

output "private_link" {
  description = "True when the workspace this project is in uses Private Link, as the workspace layer said. The cells layer refuses a project whose workspace does not."
  value       = local.enabled && local.workspace.private_link == true
}

output "customer_managed_key" {
  description = "True when the workspace this project is in has a customer-managed key, as the workspace layer said."
  value       = local.enabled && local.workspace.customer_managed_key == true
}
