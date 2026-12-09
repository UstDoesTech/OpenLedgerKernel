output "kind" {
  description = "The kind of this cloud's cell. This layer makes a principal only for lakebase."
  value       = module.kinds.kinds["azure"]
}

output "application_id" {
  description = "The service principal's application id, the name its Postgres role is bound to (K-24bj) and the client id of its sign-in. It names an identity and is not a credential. Null when this cloud's cell is not Lakebase."
  value       = module.principal.application_id
}

output "federated" {
  description = "True when the machine signs in by federation of its own identity, so there is no client secret anywhere. False when the fallback made one (decision D-28), or when the cell is not Lakebase."
  value       = module.principal.federated
}

output "client_store_ref" {
  description = "Where the fallback client secret is kept, as a reference and never the value. Null when federation is allowed or the cell is not Lakebase."
  value       = module.principal.client_store_ref
}
