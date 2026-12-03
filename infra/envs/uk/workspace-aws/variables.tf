variable "state_bucket" {
  description = "The bucket that holds the state, read to find the private-access layer's outputs. It names a bucket, it is not a credential. Supply it as the TF_VAR_state_bucket secret."
  type        = string
}

variable "databricks_account_id" {
  description = "The Databricks account id on AWS. It names an account, it is not a credential. Supply it as the TF_VAR_databricks_account_id secret. The provider's sign-in is not a variable: the workflow gives it to this layer only, through scripts/databricks_credential.py (S-08)."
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
