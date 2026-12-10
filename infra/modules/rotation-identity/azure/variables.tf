variable "name" {
  description = "The identity's name."
  type        = string
}

variable "location" {
  description = "The region the identity is kept in, from modules/regions."
  type        = string
}

variable "environment" {
  description = "The GitHub environment whose token the identity trusts, and no other."
  type        = string
}

variable "subject_prefix" {
  description = "The start of the token's subject: repo:<owner>/<repository>, or the immutable form the repository sends."
  type        = string
}

variable "vault_id" {
  description = "The Key Vault that holds the Azure cell's API secret. The identity's roles are on this vault only."
  type        = string
}

variable "tags" {
  description = "Tags for the resource group."
  type        = map(string)
  default     = {}
}

variable "extra_vault_roles" {
  description = "Roles on the vault beyond the shared list in infra/rotation-identity.json. Only the certificate renewal identity uses it, to import a certificate (S-16c), so the rotation identity does not hold that right."
  type        = list(string)
  default     = []
}
