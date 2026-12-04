variable "geo" {
  description = "The geo the environment belongs to, for example \"uk\". Its region in each cloud is the one a Lakebase cell would run in."
  type        = string
}

variable "cell_kind" {
  description = "Who runs each cell's Postgres by default: \"self_hosted\" (three machines running the node image), \"managed\" (the cloud's own service) or \"lakebase\" (Databricks Lakebase). A cloud that cell_kinds does not name takes this."
  type        = string
  default     = "self_hosted"

  validation {
    condition     = contains(["self_hosted", "managed", "lakebase"], var.cell_kind)
    error_message = "The cell kind must be self_hosted, managed or lakebase."
  }
}

variable "cell_kinds" {
  description = "The kind of each cloud's cell on its own, as a map from \"aws\", \"azure\" or \"gcp\" to \"self_hosted\", \"managed\" or \"lakebase\". A cloud it does not name takes cell_kind."
  type        = map(string)
  default     = {}

  validation {
    condition     = alltrue([for cloud in keys(var.cell_kinds) : contains(["aws", "azure", "gcp"], cloud)])
    error_message = "cell_kinds may name aws, azure and gcp only."
  }

  validation {
    condition     = alltrue([for kind in values(var.cell_kinds) : contains(["self_hosted", "managed", "lakebase"], kind)])
    error_message = "Each kind in cell_kinds must be self_hosted, managed or lakebase."
  }
}
