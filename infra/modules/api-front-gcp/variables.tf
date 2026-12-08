variable "name" {
  description = "Name prefix for every resource, for example \"ledger-uk-gcp-api\". Lower case letters, digits and hyphens."
  type        = string
}

variable "network_name" {
  description = "The VPC network's name, from the network layer. The firewall rule is made in it."
  type        = string
}

variable "api_service_account_email" {
  description = "The API machine's service account. The firewall rule applies to machines that run as it, and to no others."
  type        = string
}

variable "instance_self_link" {
  description = "The API machine. Each cell has one, so there is one backend."
  type        = string
}

variable "zone" {
  description = "The zone the API machine is in."
  type        = string
}

variable "api_port" {
  description = "The API's public port, where the load balancer sends traffic and checks health."
  type        = number
  default     = 8443
}

variable "address" {
  description = "The reserved global address of the front, from the layer. It is reserved there so the API can be told it is a proxy (Google adds the load balancer's own address to X-Forwarded-For)."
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

variable "certificate_validated" {
  description = "False makes only the certificate and its DNS authorisation, whose record is printed, so the owner can make it. True, once that record exists and the certificate is ACTIVE, makes the load balancer, its rules and the security policy."
  type        = bool
  default     = false
}

variable "client_cidrs" {
  description = "Public address ranges that may reach the load balancer, for example one person's /32. None means nothing is allowed. 0.0.0.0/0 and ::/0 are refused here: to take the whole internet, say so with open_to_internet. Not a secret."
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
  description = "Takes connections from any address. It is a deliberate switch of its own, and the API must have been told which ranges are the front's (LEDGER_TRUSTED_PROXIES, K-23d), so each address has its own sign-in limit. The rate limit applies either way."
  type        = bool
  default     = false
}

variable "rate_limit" {
  description = "Requests allowed from one address in the window before it is refused."
  type        = number
  default     = 300

  validation {
    condition     = var.rate_limit >= 10 && var.rate_limit <= 20000
    error_message = "The rate limit must be between 10 and 20000."
  }
}

variable "rate_window_seconds" {
  description = "The window for the rate limit. Cloud Armor allows 60, 120, 300 or 600 here."
  type        = number
  default     = 300

  validation {
    condition     = contains([60, 120, 300, 600], var.rate_window_seconds)
    error_message = "The window must be 60, 120, 300 or 600 seconds."
  }
}

variable "labels" {
  description = "Extra labels for every resource that takes them."
  type        = map(string)
  default     = {}
}
