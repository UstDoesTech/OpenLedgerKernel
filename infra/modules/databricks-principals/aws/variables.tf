variable "enabled" {
  description = "True when the cell runs Lakebase. When false the module makes nothing at all."
  type        = bool
}

variable "name" {
  description = "A name for the cell's service principal, for example \"ledger-uk-aws-1\"."
  type        = string
}

variable "workspace_id" {
  description = "The cell's Databricks workspace, from the workspace layer. The principal is made a plain user of this workspace and no other."
  type        = string
}

variable "project_id" {
  description = "This cell's Lakebase project, and only this one. The principal may connect to it and to no other cell's project."
  type        = string
}

variable "project_managers" {
  description = "Who keeps CAN_MANAGE on the project. The permission resource replaces the project's whole access list, so the people and principals that must keep control are named here: at least one."
  type = list(object({
    user_name              = optional(string)
    service_principal_name = optional(string)
  }))

  validation {
    condition     = length(var.project_managers) > 0 && alltrue([for m in var.project_managers : (m.user_name != null) != (m.service_principal_name != null)])
    error_message = "project_managers must name at least one manager, each by a user_name or a service_principal_name."
  }
}

variable "machine_role_arn" {
  description = "The API machine's IAM role, from modules/api/aws. The federation policy trusts this role and nothing else."
  type        = string
}

variable "federation_issuer" {
  description = "The token issuer of the AWS account's outbound identity federation, an https address. It names an issuer and is not a credential."
  type        = string
  default     = ""
}

variable "federation_audience" {
  description = "The audience the machine asks its token for, which the policy requires."
  type        = string
  default     = ""
}
