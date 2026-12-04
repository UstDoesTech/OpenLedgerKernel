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

variable "federation_allowed" {
  description = "True when the Databricks account allows federation of the machine's own identity. Then no client secret is made. When false the module makes one (decision D-28) and keeps it in a Key Vault secret of its own that only the machine may read."
  type        = bool
}

variable "key_vault_id" {
  description = "The tenant's Key Vault, which already holds the cell's API secret. The fallback secret goes here, in a secret of its own."
  type        = string
  default     = null
}

variable "machine_secret_role_definition_id" {
  description = "The role that lets one identity read one secret and nothing else, from modules/api/azure. The machine is given it on the fallback secret only."
  type        = string
  default     = ""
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
