output "address" {
  description = "The machine's private address. Other cells and the customers' network call it here."
  value       = google_compute_instance.api.network_interface[0].network_ip
}

output "secret_ref" {
  description = "The id of the secret that holds this cell's API secrets. It has no version until whoever issues the certificates and tokens adds one."
  value       = google_secret_manager_secret.api.id
}

output "secret_files" {
  description = "The files the secret must hold, as entries of one JSON object."
  value       = module.boot.secret_files
}

output "tls_terminates" {
  description = "Where TLS ends: the service."
  value       = module.boot.tls_terminates
}

output "database_user" {
  description = "The IAM database user of the machine's service account on a managed cell: the name the service signs in as. Null for a self-hosted cell. A name, not a credential."
  value       = one(google_sql_user.database[*].name)
}

output "instance_self_link" {
  description = "The machine, for the load balancer's instance group. A link, never a credential."
  value       = google_compute_instance.api.self_link
}

output "zone" {
  description = "The zone the machine is in."
  value       = google_compute_instance.api.zone
}

output "service_account_email" {
  description = "The machine's service account. The load balancer's firewall rule applies to machines that run as it."
  value       = google_service_account.api.email
}
