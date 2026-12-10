variable "name" {
  description = "Name prefix for every resource, for example \"ledger-uk-azure-api\"."
  type        = string
}

variable "resource_group_name" {
  description = "The resource group for the Front Door profile, which is a global resource. It comes from the network layer."
  type        = string
}

variable "origin_host_name" {
  description = "The API machine's public address or name, where Front Door sends traffic. Front Door's Standard tier cannot reach a private address (D-36), so the API's network security group allows only Front Door's service tag. Never written in the repository, which is public."
  type        = string
}

variable "origin_host_header" {
  description = "The name Front Door sends as the host to the origin, and checks the origin's certificate against. Empty sends origin_host_name. Front Door accepts only an origin certificate from a public authority, so this must be a name that certificate covers."
  type        = string
  default     = ""
}

variable "origin_certificate_name_check" {
  description = "Whether Front Door checks that the origin's certificate matches the name it connects to. It should stay true. False is for a person to choose with a reason, and the plan shows it."
  type        = bool
  default     = true
}

variable "api_port" {
  description = "The API's public port, where Front Door sends traffic and checks health."
  type        = number
  default     = 8443
}

variable "api_network_security_group_name" {
  description = "The API tier's network security group. This module lets Front Door's service tag reach the API's port in it, and nothing else."
  type        = string
}

variable "api_subnet_cidrs" {
  description = "The API tier's ranges. The rule that lets Front Door in is limited to them."
  type        = list(string)
}

variable "key_vault_id" {
  description = "The platform vault that holds the certificate."
  type        = string
}

variable "key_vault_certificate_name" {
  description = "The name of the Key Vault certificate (not a secret) that the renewal workflow imports. Front Door reads certificates, not secrets, so the workflow must import the PFX as a certificate (S-16c)."
  type        = string
}

variable "key_vault_certificate_id" {
  description = "The versionless id of that certificate, such as https://<vault>.vault.azure.net/certificates/<name>. Front Door picks up each new version. An identifier, never a credential."
  type        = string
}

variable "domain_name" {
  description = "The name the page is served on, such as \"page.example.org\". The owner gives it when applying. Never written in the repository, which is public."
  type        = string

  validation {
    condition     = can(regex("^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\\.)+[a-z]{2,63}$", var.domain_name))
    error_message = "Give one lower-case name, such as page.example.org, with no wildcard and no trailing dot."
  }
}

variable "certificate_ready" {
  description = "False makes nothing, so the renewal workflow can put the certificate in the vault first (D-31, I-06c). True, once the vault holds a certificate for the name, makes the front."
  type        = bool
  default     = false
}

variable "client_cidrs" {
  description = "Public address ranges that may reach the front, for example one person's /32. None means nothing is allowed. 0.0.0.0/0 and ::/0 are refused here: to take the whole internet, say so with open_to_internet. Not a secret."
  type        = list(string)
  default     = []

  validation {
    condition = alltrue([
      for c in var.client_cidrs :
      can(cidrhost(c, 0)) && !strcontains(c, ":") && tonumber(split("/", c)[1]) >= 8
    ])
    error_message = "Each range must be an IPv4 range with a prefix of /8 or longer. 0.0.0.0/0 and ::/0 are refused: use open_to_internet to take the whole internet."
  }
}

variable "open_to_internet" {
  description = "Takes connections from any address. It is a deliberate switch of its own, and the API must have been told which ranges are Front Door's (LEDGER_TRUSTED_PROXIES, K-23d), so each address has its own sign-in limit. The rate limit applies either way."
  type        = bool
  default     = false
}

variable "rate_limit" {
  description = "Requests allowed from one address in the window before it is blocked."
  type        = number
  default     = 300

  validation {
    condition     = var.rate_limit >= 10 && var.rate_limit <= 20000
    error_message = "The rate limit must be between 10 and 20000."
  }
}

variable "rate_window_seconds" {
  description = "The window for the rate limit. The firewall allows 60 or 300."
  type        = number
  default     = 300

  validation {
    condition     = contains([60, 300], var.rate_window_seconds)
    error_message = "The window must be 60 or 300 seconds."
  }
}

variable "tags" {
  description = "Extra tags for every resource."
  type        = map(string)
  default     = {}
}
