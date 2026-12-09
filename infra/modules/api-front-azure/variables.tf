variable "name" {
  description = "Name prefix for every resource, for example \"ledger-uk-azure-api\"."
  type        = string
}

variable "location" {
  description = "The Azure region. It comes from modules/regions."
  type        = string
}

variable "resource_group_name" {
  description = "The network's resource group, from the network layer."
  type        = string
}

variable "edge_subnet_id" {
  description = "The edge tier's first subnet, from the network layer. The gateway has it to itself."
  type        = string
}

variable "edge_subnet_cidrs" {
  description = "The edge tier's three ranges. The API is told these are its proxy, and its network security group lets them reach the API's port."
  type        = list(string)
}

variable "api_subnet_cidrs" {
  description = "The API tier's three ranges. The edge tier's group lets the gateway reach the API's port in them, and nowhere else inside the network."
  type        = list(string)
}

variable "edge_network_security_group_name" {
  description = "The edge tier's default-deny network security group, from the network layer. This module adds the gateway's rules to it and nothing else."
  type        = string
}

variable "api_network_security_group_name" {
  description = "The API tier's network security group. This module lets the edge tier reach the API's port in it."
  type        = string
}

variable "api_address" {
  description = "The API machine's private address. The gateway's one backend."
  type        = string
}

variable "api_port" {
  description = "The API's public port, where the gateway sends traffic and checks health."
  type        = number
  default     = 8443
}

variable "key_vault_id" {
  description = "The platform vault that holds the certificate's secret."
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
  description = "False makes only the secret the certificate is kept in, and the identity that may read it, so the renewal workflow can fill it (D-31, I-06c). True, once the secret holds a certificate for the name, makes the gateway and everything it needs."
  type        = bool
  default     = false
}

variable "backend_root_certificate" {
  description = "The public certificate of the authority that signed the API machine's certificate, in PEM. The gateway checks the machine's certificate against it. It is a public certificate and not a secret, but it is never written in the repository."
  type        = string
  default     = ""
}

variable "backend_host_name" {
  description = "The name on the API machine's certificate. The gateway sends it as the server name, and the certificate must match it. Empty sends the machine's address."
  type        = string
  default     = ""
}

variable "client_cidrs" {
  description = "Public address ranges that may reach the gateway, for example one person's /32. None means nothing is allowed. 0.0.0.0/0 and ::/0 are refused here: to take the whole internet, say so with open_to_internet. Not a secret."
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
  description = "Takes connections from any address. It is a deliberate switch of its own, and the API must have been told which ranges are the gateway's (LEDGER_TRUSTED_PROXIES, K-23d), so each address has its own sign-in limit. The rate limit applies either way."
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
