variable "state_bucket" {
  description = "The bucket that holds the state, read to find the workspace, Lakebase, api and cell-first layers' outputs. It names a bucket, it is not a credential. Supply it as the TF_VAR_state_bucket secret."
  type        = string
}

variable "cell_kind" {
  description = "Who runs each cell's Postgres by default: self_hosted, managed or lakebase. This layer makes a principal and a permission only for a cloud whose kind is lakebase. Not a secret."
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

variable "databricks_account_id" {
  description = "The Databricks account id. It names an account, it is not a credential. Supply it as the TF_VAR_databricks_account_id secret. The provider's sign-in is not a variable: the workflow gives it to this layer only, through scripts/databricks_credential.py (S-08)."
  type        = string
}

variable "federation_allowed" {
  description = "True when the Databricks account allows federation of the API machine's own identity, so that no client secret is made. When false the principals module makes one and keeps it in a secret of its own that only the machine may read (decision D-28). No default: a person says which. Not a secret."
  type        = bool
}

variable "federation_issuer" {
  description = "The token issuer of the outbound identity federation the machine signs in with, an https address. Needed when federation_allowed is true. It names an issuer and is not a credential."
  type        = string
  default     = ""
}

variable "federation_audience" {
  description = "The audience the machine asks its token for, which the federation policy requires. Needed when federation_allowed is true. Not a secret."
  type        = string
  default     = ""
}

variable "project_managers" {
  description = "Who keeps CAN_MANAGE on the project: the permission replaces the project's whole access list, so name the people and the account's service principal that must keep control, at least one. It names people, so supply it as the TF_VAR_project_managers secret, a JSON list of objects with user_name or service_principal_name. No default."
  type = list(object({
    user_name              = optional(string)
    service_principal_name = optional(string)
  }))
  sensitive = true
}

variable "azure_subscription_id" {
  description = "The Azure subscription that holds the platform. It names an account, it is not a credential. Supply it as the TF_VAR_azure_subscription_id secret."
  type        = string
}
