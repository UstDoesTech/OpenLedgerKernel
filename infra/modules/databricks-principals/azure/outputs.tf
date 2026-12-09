output "application_id" {
  description = "The service principal's application id, the name its Postgres role is bound to (K-24bj) and the client id of its sign-in. It names an identity and is not a credential. Null when the cell does not run Lakebase."
  value       = one(databricks_service_principal.cell[*].application_id)
}

output "service_principal_id" {
  description = "The service principal's id in the account. Null when the cell does not run Lakebase."
  value       = one(databricks_service_principal.cell[*].id)
}

output "federated" {
  description = "True when the machine signs in by federation of its own identity, so there is no client secret anywhere. False when the fallback made one, or when the cell does not run Lakebase."
  value       = local.federated
}

output "client_store_ref" {
  description = "Where the fallback client secret is kept, as a reference and never the value. Null when federation is allowed or the cell does not run Lakebase."
  value       = one(azurerm_key_vault_secret.client[*].versionless_id)
}
