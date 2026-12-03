variable "name" {
  description = "A name for the endpoints and their security groups."
  type        = string
}

variable "vpc_id" {
  description = "The VPC the machines are in."
  type        = string
}

variable "region" {
  description = "The AWS region. It comes from modules/regions. A region with no service names in infra/databricks_privatelink.json is refused."
  type        = string
}

variable "subnet_ids" {
  description = "The subnets the two endpoints sit in. The API tier's, which have no route to the internet."
  type        = list(string)
}

variable "client_security_group_id" {
  description = "The API tier's security group. It is the only client, and gets one egress rule for each endpoint."
  type        = string
}

variable "private_dns" {
  description = "Whether the endpoints have private DNS names. Databricks says to turn it on once the endpoints are registered, and requests are refused until then."
  type        = bool
  default     = true
}

variable "tags" {
  description = "Tags for every resource."
  type        = map(string)
  default     = {}
}
