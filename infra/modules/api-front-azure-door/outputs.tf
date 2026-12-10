output "endpoint_host_name" {
  description = "The Front Door endpoint's own name, which the public name points at with a CNAME record. Front Door has no fixed address to give. Empty until certificate_ready is true."
  value       = var.certificate_ready ? azurerm_cdn_frontdoor_endpoint.this[0].host_name : ""
}

output "domain_validation_token" {
  description = "The value of the _dnsauth TXT record that proves the name to Front Door. An identifier for a DNS record, not a credential. Empty until certificate_ready is true."
  value       = var.certificate_ready ? azurerm_cdn_frontdoor_custom_domain.this[0].validation_token : ""
}

output "front_door_id" {
  description = "The profile's unique id, which Front Door sends in the X-Azure-FDID header. The API's front rule checks it (D-36). An identifier, not a credential. Empty until certificate_ready is true."
  value       = var.certificate_ready ? azurerm_cdn_frontdoor_profile.this[0].resource_guid : ""
}

output "key_exchange_groups" {
  description = "The key exchange groups the custom domain offers, hybrid post-quantum first (D-34, D-35)."
  value       = local.key_exchange_groups
}

output "firewall_policy_attached" {
  description = "Whether the firewall policy with the allow-list and rate limit is attached to the domain."
  value       = var.certificate_ready
}
