output "certificate_validation_record" {
  description = "The DNS record the owner must make, at whoever hosts the name, to prove it and so let the certificate be issued. A CNAME. No account identifier is in it."
  value = {
    name  = google_certificate_manager_dns_authorization.this.dns_resource_record[0].name
    type  = google_certificate_manager_dns_authorization.this.dns_resource_record[0].type
    value = google_certificate_manager_dns_authorization.this.dns_resource_record[0].data
  }
}

output "address" {
  description = "The front's public IPv4 address, which the public name's pool points at. Empty until certificate_validated is true."
  value       = var.certificate_validated ? var.address : ""
}

output "security_policy_attached" {
  description = "Whether the security policy with the allow-list and rate limit is attached to the backend."
  value       = var.certificate_validated
}
