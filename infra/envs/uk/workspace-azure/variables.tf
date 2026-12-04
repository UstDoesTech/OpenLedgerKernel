variable "azure_subscription_id" {
  description = "The Azure subscription that holds the platform. It names an account, it is not a credential. Supply it as the TF_VAR_azure_subscription_id secret."
  type        = string
}

variable "state_bucket" {
  description = "The bucket that holds the state, read to find the networks and private-access layers' outputs. It names a bucket, it is not a credential. Supply it as the TF_VAR_state_bucket secret."
  type        = string
}

variable "databricks_account_id" {
  description = "The Databricks account id on Azure. It names an account, it is not a credential. Supply it as the TF_VAR_databricks_account_id secret. The provider's sign-in is not a variable: the workflow gives it to this layer only, through scripts/databricks_credential.py (S-08)."
  type        = string
}

variable "databricks_application_object_id" {
  description = "The object id, in this tenant, of the AzureDatabricks enterprise application. It names an identity, it is not a credential. Supply it as the TF_VAR_databricks_application_object_id secret."
  type        = string
}

variable "owner_email" {
  description = "The email address of the account owner, who is made an administrator of the workspace (decision D-26). It has no default and no address is in this repository. Supply it as the TF_VAR_owner_email secret, so that anyone can run the layer in their own account."
  type        = string
  sensitive   = true
}

variable "workspace_name" {
  description = "The workspace's name. Not a secret."
  type        = string
  default     = "ledger"
}

variable "workspace_cidr" {
  description = "A /24 for the workspace's own network. It sits outside every range in infra/address_plan.json, which a test checks. Not a secret."
  type        = string
  default     = "10.40.0.0/24"
}

variable "cell_kind" {
  description = "Who runs each cell's Postgres by default: self_hosted, managed or lakebase. This layer makes a workspace only for a cloud whose kind is lakebase. Not a secret."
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
