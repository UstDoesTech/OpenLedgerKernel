output "name" {
  description = "The public name, or null when nothing was made."
  value       = var.enabled ? var.name : null
}

output "cells" {
  description = "The cells the name answers with when they are healthy, by name. No address is shown."
  value       = local.names
}

output "ttl" {
  description = "Seconds a caller may keep an answer."
  value       = var.enabled ? var.ttl : null
}
