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

variable "machine_role_name" {
  description = "The API machine's IAM role name, from modules/api/aws. Used only for the fallback, to let the machine read its client secret."
  type        = string
  default     = ""
}

variable "federation_allowed" {
  description = "True when the Databricks account allows federation of the machine's own identity. Then no client secret is made. When false the module makes one (decision D-28) and keeps it in a secret of its own that only the machine may read."
  type        = bool
}

variable "kms_key_arn" {
  description = "The key that encrypts the fallback secret, which is the key the machine already uses for its API secret."
  type        = string
  default     = null
}

variable "disposable" {
  description = "The environment is thrown away and made again, so the fallback secret has no recovery window. Leave false for anything else."
  type        = bool
  default     = false
}

variable "tags" {
  description = "Tags for the fallback secret."
  type        = map(string)
  default     = {}
}

variable "secret_name" {
  description = "The name the client secret is kept under in the cloud's secret manager. The api layer decides it, because the machine reads the secret by name before this module exists. Not a secret."
  type        = string
}

variable "workspace_url" {
  description = "The https address of the cell's Databricks workspace, which goes in the sign-in file the machine reads. Needed when a client secret is made. Not a secret."
  type        = string
  default     = ""
}

variable "endpoint" {
  description = "The Lakebase endpoint's resource name, projects/<project>/branches/<branch>/endpoints/<endpoint>, which goes in the sign-in file the machine reads. Needed when a client secret is made. Not a secret."
  type        = string
  default     = ""
}
