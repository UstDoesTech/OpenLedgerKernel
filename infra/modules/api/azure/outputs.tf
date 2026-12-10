output "address" {
  description = "The machine's private address. Other cells and the customers' network call it here."
  value       = azurerm_network_interface.api.private_ip_address
}

output "public_address" {
  description = "The machine's public address when it has one (public_address is true), where Front Door sends traffic. Empty otherwise. Reachable only from Front Door's service tag."
  value       = var.public_address ? azurerm_public_ip.api[0].ip_address : ""
}

output "secret_ref" {
  description = "The versionless id of the secret that holds this cell's API secrets. It is empty until whoever issues the certificates and tokens fills it."
  value       = azurerm_key_vault_secret.api.versionless_id
}

output "secret_files" {
  description = "The files the secret must hold, as entries of one JSON object."
  value       = module.boot.secret_files
}

output "tls_terminates" {
  description = "Where TLS ends: the service."
  value       = module.boot.tls_terminates
}

output "machine_principal_id" {
  description = "The object id of the machine's managed identity. It is the identity a Databricks federation policy trusts for a Lakebase cell (I-01we). It names an identity and is not a credential."
  value       = azurerm_linux_virtual_machine.api.identity[0].principal_id
}

output "machine_tenant_id" {
  description = "The tenant the machine's managed identity belongs to."
  value       = azurerm_linux_virtual_machine.api.identity[0].tenant_id
}

output "secret_role_definition_id" {
  description = "The role that lets one identity read one secret and nothing else. The Lakebase principals module gives it to the machine on one more secret, when federation is not allowed (decision D-28)."
  value       = azurerm_role_definition.secret.role_definition_resource_id
}

output "databricks_secret_name" {
  description = "The name of the Key Vault secret that holds the machine's Databricks sign-in for a Lakebase cell. lakebase-access-azure makes the secret under exactly this name in the platform vault. A name, never a value."
  value       = local.databricks_secret_name
}

output "database_principal" {
  description = "On a managed cell, the one identity that may sign in to the database and the role it signs in as: the machine's managed identity (by object id and tenant) and the role. K-24cb makes the role for this object id and no other. Null for a self-hosted cell. Names and ids, never a credential."
  value = var.database_resource_id == null ? null : {
    role      = var.database_role
    object_id = azurerm_linux_virtual_machine.api.identity[0].principal_id
    tenant_id = azurerm_linux_virtual_machine.api.identity[0].tenant_id
  }
}
