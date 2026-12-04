variable "state_bucket" {
  description = "The bucket that holds the state, read to find the workspace and cell-first layers' outputs. It names a bucket, it is not a credential. Supply it as the TF_VAR_state_bucket secret."
  type        = string
}

variable "cell_kind" {
  description = "Who runs each cell's Postgres by default: self_hosted, managed or lakebase. This layer makes a project only for a cloud whose kind is lakebase. Not a secret."
  type        = string
  default     = "self_hosted"

  validation {
    condition     = contains(["self_hosted", "managed", "lakebase"], var.cell_kind)
    error_message = "The cell kind must be self_hosted, managed or lakebase."
  }
}

variable "cell_kinds" {
  description = "The kind of each cloud's cell on its own, as a map from \"aws\", \"azure\" or \"gcp\" to a kind. A cloud it does not name takes cell_kind. The same value as the cells layer takes. Not a secret."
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

variable "deletion_protection" {
  description = "Protect the project's production branch from deletion. Leave true for any cell that holds data. Not used in a disposable environment, which is thrown away. Not a secret."
  type        = bool
  default     = true
}
