output "kinds" {
  description = "Each cloud's kind, by \"aws\", \"azure\" and \"gcp\": self_hosted, managed or lakebase."
  value       = local.kinds

  precondition {
    condition     = length(local.refused) == 0
    error_message = "Lakebase is not offered in ${join(", ", local.refused)}, so a Lakebase cell cannot run there (infra/lakebase_regions.json). Use managed or self_hosted for that cloud."
  }
}

output "lakebase" {
  description = "For each cloud, whether its cell is Lakebase. The workspace and Lakebase layers make something only where this is true."
  value       = { for cloud in local.clouds : cloud => local.kinds[cloud] == "lakebase" }
}
