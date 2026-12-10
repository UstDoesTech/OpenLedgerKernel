variable "enabled" {
  description = "Whether to make the name. False makes nothing."
  type        = bool
  default     = true
}

variable "account_id" {
  description = "The Cloudflare account id, which the pools and the health check belong to. It names an account and is not a credential."
  type        = string
  default     = ""
}

variable "zone_id" {
  description = "The id of the Cloudflare zone that holds the name. It names a zone and is not a credential."
  type        = string
  default     = ""
}

variable "name" {
  description = "The public name, as a full host name such as \"ledger.example.com\". It must be inside the zone."
  type        = string
  default     = ""
}

variable "targets" {
  description = "The cells' API addresses, as a map from the cell's name to the host name or address its API answers on. A cell with no public address is left out. At least one when the name is made."
  type        = map(string)
  default     = {}
}

variable "health_path" {
  description = "The path the health check asks each cell for. /healthz answers 200 only when the cell holds the leases of the accounts homed in it, and says nothing about any tenant."
  type        = string
  default     = "/healthz"

  validation {
    condition     = startswith(var.health_path, "/")
    error_message = "The health path starts with a slash."
  }
}

variable "interval" {
  description = "Seconds between health checks of one cell."
  type        = number
  default     = 60

  validation {
    condition     = var.interval >= 15 && var.interval <= 600
    error_message = "The interval is between 15 and 600 seconds."
  }
}

variable "timeout" {
  description = "Seconds a cell has to answer one health check."
  type        = number
  default     = 5

  validation {
    condition     = var.timeout >= 1 && var.timeout <= 30
    error_message = "The timeout is between 1 and 30 seconds."
  }
}

variable "retries" {
  description = "How many times a failed check is tried again at once before the cell counts as down."
  type        = number
  default     = 2

  validation {
    condition     = var.retries >= 0 && var.retries <= 5
    error_message = "The retries are between 0 and 5."
  }
}

variable "ttl" {
  description = "Seconds a caller may keep an answer. A failover shows within about this time plus the check's interval. The name is DNS only, so each client address stays visible to the allow-list and the sign-in limits."
  type        = number
  default     = 60

  validation {
    condition     = var.ttl >= 30 && var.ttl <= 600
    error_message = "The time to live is between 30 and 600 seconds."
  }
}

variable "steering_policy" {
  description = "How the healthy cells are chosen: off (in the order of the cells' names), random, or dynamic_latency (the quickest answer from where the caller is)."
  type        = string
  default     = "dynamic_latency"

  validation {
    condition     = contains(["off", "random", "dynamic_latency"], var.steering_policy)
    error_message = "The steering policy is off, random or dynamic_latency."
  }
}

variable "frontdoor_validation_token" {
  description = "The value of the _dnsauth TXT record that proves the name to Azure Front Door (S-16b). Empty makes no record. An identifier for a DNS record, not a credential."
  type        = string
  default     = ""
}
