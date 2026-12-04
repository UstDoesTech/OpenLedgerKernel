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
