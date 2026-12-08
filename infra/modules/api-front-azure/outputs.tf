output "certificate_secret_name" {
  description = "The name of the Key Vault secret the certificate goes in, as a base-64 PFX with no password. The renewal workflow writes it (I-06c). A name, never a value."
  value       = azurerm_key_vault_secret.certificate.name
}

output "address" {
  description = "The gateway's public IPv4 address, which the public name's pool points at. Empty until certificate_ready is true."
  value       = var.certificate_ready ? azurerm_public_ip.this[0].ip_address : ""
}

output "firewall_policy_attached" {
  description = "Whether the web application firewall policy with the allow-list and rate limit is attached to the gateway."
  value       = var.certificate_ready
}
