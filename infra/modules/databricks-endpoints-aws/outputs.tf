output "endpoint_ids" {
  description = "The ids of the Databricks workspace and performance-intensive endpoints, by name. The workspace layer registers them with the Databricks account."
  value       = { for name, e in aws_vpc_endpoint.databricks : name => e.id }
}
