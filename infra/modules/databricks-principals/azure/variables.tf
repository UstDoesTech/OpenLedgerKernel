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

variable "machine_principal_id" {
  description = "The object id of the API machine's managed identity, from modules/api/azure. The federation policy trusts this identity and nothing else. It names an identity and is not a credential."
  type        = string
}

variable "tenant_id" {
  description = "The Azure tenant the machine's identity belongs to. Its issuer address is made from it."
  type        = string
}

variable "federation_audience" {
  description = "The audience the machine asks its token for, which the policy requires."
  type        = string
  default     = ""
}
