variable "enabled" {
  description = "True when the cell runs Lakebase. When false the module makes nothing at all."
  type        = bool
}

variable "project_id" {
  description = "This cell's Lakebase project, and only this one. The principal may connect to it and to no other cell's project."
  type        = string
}

variable "application_id" {
  description = "The application id of the cell's service principal, from modules/databricks-principals. It names an identity and is not a credential."
  type        = string
  default     = null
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
