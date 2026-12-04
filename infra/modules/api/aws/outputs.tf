output "address" {
  description = "The machine's private address. Other cells and the customers' network call it here."
  value       = aws_instance.api.private_ip
}

output "secret_ref" {
  description = "The ARN of the secret that holds this cell's API secrets. It is empty until whoever issues the certificates and tokens fills it."
  value       = aws_secretsmanager_secret.api.arn
}

output "secret_files" {
  description = "The files the secret must hold, as entries of one JSON object."
  value       = module.boot.secret_files
}

output "tls_terminates" {
  description = "Where TLS ends: the service."
  value       = module.boot.tls_terminates
}

output "instance_id" {
  description = "The machine's id, so a load balancer can send it traffic."
  value       = aws_instance.api.id
}

output "machine_role_arn" {
  description = "The machine's IAM role. It is the identity a Databricks federation policy trusts for a Lakebase cell (I-01we). A role's ARN names it and is not a credential."
  value       = aws_iam_role.api.arn
}

output "machine_role_name" {
  description = "The machine's IAM role name, for the one policy that lets it read a Databricks client secret when federation is not allowed (decision D-28)."
  value       = aws_iam_role.api.name
}

output "databricks_secret_name" {
  description = "The name of the secret that holds the machine's Databricks sign-in for a Lakebase cell. lakebase-access-aws makes the secret under exactly this name and lets the machine's role read it. A name, never a value."
  value       = local.databricks_secret_name
}
