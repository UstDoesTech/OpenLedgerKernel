output "name" {
  description = "The public name, or null when none is set. A host name, not a credential."
  value       = module.name.name
}

output "cells" {
  description = "The cells the name answers with when they are healthy, by name. No address is shown."
  value       = module.name.cells
}

output "ttl" {
  description = "Seconds a caller may keep an answer."
  value       = module.name.ttl
}
