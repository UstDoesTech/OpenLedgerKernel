variable "state_bucket" {
  description = "The bucket that holds the state, read to find the api layer's outputs. It names a bucket, it is not a credential. Supply it as the TF_VAR_state_bucket secret."
  type        = string
}

variable "public_name" {
  description = "The public name of the API, as a full host name inside the Cloudflare zone. Empty means no name: the layer makes nothing. It names a host and is not a credential. Supply it as the TF_VAR_public_name secret."
  type        = string
  default     = ""
}

variable "cloudflare_account_id" {
  description = "The Cloudflare account id, which the health check and the pools belong to. It names an account and is not a credential. Supply it as the TF_VAR_cloudflare_account_id secret."
  type        = string
  default     = ""
}

variable "cloudflare_zone_id" {
  description = "The id of the Cloudflare zone that holds the public name. It names a zone and is not a credential. Supply it as the TF_VAR_cloudflare_zone_id secret."
  type        = string
  default     = ""
}

variable "additional_targets" {
  description = "Cells whose API has a public address that no layer makes yet, as a map from the cell's name to its host name or address. The AWS cell's load balancer is read from the api layer and needs no entry here. It names hosts and is not a credential. Supply it as the TF_VAR_additional_targets secret."
  type        = map(string)
  default     = {}
}
