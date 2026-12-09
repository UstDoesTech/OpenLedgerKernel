variable "name" {
  description = "A name for the workspace and the objects that belong to it, for example \"ledger-uk\"."
  type        = string
}

variable "region" {
  description = "The AWS region of the workspace. It comes from modules/regions."
  type        = string
}

variable "account_id" {
  description = "The Databricks account id. It names an account, it is not a credential. The layer sets it as a variable, and the provider's own sign-in comes from the credentialed workflow (S-08)."
  type        = string
}

variable "owner_email" {
  description = "The email address of the account owner, who is made an administrator of the workspace. It reaches the layer as a TF_VAR_ secret, so there is no default and no address in this repository."
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.owner_email))
    error_message = "owner_email must be an email address."
  }
}

variable "vpc_endpoint_ids" {
  description = "The AWS ids of the workspace endpoint and the performance-intensive endpoint, from modules/databricks-endpoints-aws, by the names it gives them. Both are required: the workspace is refused without Private Link."
  type        = map(string)

  validation {
    condition     = alltrue([for key in ["databricks_workspace_endpoint", "databricks_performance_endpoint"] : try(length(var.vpc_endpoint_ids[key]) > 0, false)])
    error_message = "vpc_endpoint_ids must hold databricks_workspace_endpoint and databricks_performance_endpoint. A workspace without Private Link is refused."
  }
}

variable "disposable" {
  description = "True for an environment that is made to be thrown away: the key is deleted after 7 days instead of 30."
  type        = bool
  default     = false
}

variable "tags" {
  description = "Tags for the key."
  type        = map(string)
  default     = {}
}
