variable "name" {
  description = "A name for the workspace and the objects that belong to it, for example \"ledger-uk\"."
  type        = string
}

variable "location" {
  description = "The Azure region of the workspace. It comes from modules/regions. A region with no service-direct entry in infra/databricks_privatelink.json is refused."
  type        = string
}

variable "resource_group_name" {
  description = "The resource group the workspace's network and endpoints go in, from the networks layer."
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

variable "workspace_cidr" {
  description = "A /24 for the workspace's own virtual network, split into three /26 subnets: the two the workspace is injected into and the one that holds the private endpoints. It must not overlap the platform network or any range in infra/address_plan.json."
  type        = string

  validation {
    condition     = can(cidrhost(var.workspace_cidr, 0)) && try(tonumber(split("/", var.workspace_cidr)[1]) == 24, false)
    error_message = "workspace_cidr must be a /24."
  }
}

variable "platform_network" {
  description = "The platform's virtual network, which the API machines are on. The workspace network is peered with it, and its private DNS zone is linked to it."
  type = object({
    id                  = string
    name                = string
    resource_group_name = string
  })
}

variable "client_cidrs" {
  description = "The API tier's subnets. Only they may reach the endpoints, on the ports in infra/flows.json."
  type        = list(string)

  validation {
    condition     = length(var.client_cidrs) > 0 && alltrue([for c in var.client_cidrs : can(cidrhost(c, 0))])
    error_message = "client_cidrs must hold at least one address range."
  }
}

variable "key_vault_id" {
  description = "The platform's Key Vault, from the private-access layer. It is purge-protected, which a customer-managed key needs. The key is made in it."
  type        = string
}

variable "databricks_application_object_id" {
  description = "The object id, in this tenant, of the AzureDatabricks enterprise application. It is the identity that Databricks uses the key as, and it gets the one role that lets it wrap and unwrap. It names an identity, it is not a credential. Supply it as a TF_VAR_ secret."
  type        = string
}

variable "tags" {
  description = "Tags for every resource."
  type        = map(string)
  default     = {}
}
