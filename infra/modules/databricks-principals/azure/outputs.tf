output "application_id" {
  description = "The service principal's application id, the name its Postgres role is bound to (K-24bj) and the client id of its sign-in. It names an identity and is not a credential. Null when the cell does not run Lakebase."
  value       = one(databricks_service_principal.cell[*].application_id)
}

output "service_principal_id" {
  description = "The service principal's id in the account. Null when the cell does not run Lakebase."
  value       = one(databricks_service_principal.cell[*].id)
}
