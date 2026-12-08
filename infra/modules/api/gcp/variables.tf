variable "name" {
  description = "The API's name, normally the cell's name with \"-api\" after it. It names the machine, the service account and the secret."
  type        = string
}

variable "cell" {
  description = "The cell this API runs next to, as the service knows it (LEDGER_NODE)."
  type        = string
}

variable "machine_type" {
  description = "The machine type."
  type        = string
  default     = "e2-small"
}

variable "image" {
  description = "The API image in the private registry, by digest. A tag is refused."
  type        = string

  validation {
    condition     = can(regex("@sha256:[0-9a-f]{64}$", var.image))
    error_message = "The image must be given by digest, like registry.example/repo/name@sha256:<64 hex digits>. Tags are refused."
  }
}

variable "operating_system_image" {
  description = "The Flatcar Container Linux image, as a self link."
  type        = string
}

variable "region" {
  description = "The Google Cloud region. It comes from modules/regions."
  type        = string
}

variable "subnet_id" {
  description = "The private subnet the machine goes in."
  type        = string
}

variable "kms_key_id" {
  description = "The tenant's Cloud KMS key. It encrypts the secret and the disk."
  type        = string
}

variable "registry_repository_id" {
  description = "The private registry repository, as projects/<project>/locations/<location>/repositories/<repository>. The machine may read it."
  type        = string
}

variable "etcd_endpoints" {
  description = "The etcd client addresses, https only."
  type        = list(string)
}

variable "labels" {
  description = "Labels for every resource."
  type        = map(string)
  default     = {}
}

variable "trusted_proxy_cidrs" {
  description = "The ranges a load balancer in front of this machine connects from, and the load balancer's own address, which Google adds to X-Forwarded-For. The service believes the forwarded client address only from these, to limit sign-in for each address. None means it never reads the header."
  type        = list(string)
  default     = []
}

variable "migrate_database" {
  description = "Run `ledger-api migrate` once before the API starts (K-25). Off by default."
  type        = bool
  default     = false
}

variable "database_resource_id" {
  description = "The name of the cell's managed Cloud SQL instance, when the cell is managed. The machine's service account is then an IAM database user of that one instance, and of no other. Null for a self-hosted cell, which gets no such user."
  type        = string
  default     = null
}

variable "rotation_identity_email" {
  description = "The email of the rotate-credentials service account (the identities layer's `service_account` output). When it is given and the cell's database is managed, that account may read this one instance's server CA. Empty until the identities layer exists. Not a secret."
  type        = string
  default     = ""
}

variable "create_database_role" {
  description = "Runs the one-off step that makes a managed cell's application role from this machine (K-24cd). Off by default. While it is on, the machine's service account may make a short-lived token for the managed database's administrator, and that is the only time it may. Needs administrator_email and database_resource_id. Switch it on for one apply and off again."
  type        = bool
  default     = false

  validation {
    condition     = !var.create_database_role || (var.administrator_email != null && var.database_resource_id != null)
    error_message = "create_database_role needs the managed cell's administrator_email and database_resource_id."
  }
}

variable "administrator_email" {
  description = "The service account that administers the managed database, as the cell's own layer gives it. A name, never a credential. The machine may make a token for it only while create_database_role is on."
  type        = string
  default     = null
}

variable "node_identities" {
  description = "The identities of a self-hosted cell's database machines, which may read and write this cell's API secret and no other (K-19dc). The primary's first start writes the application role's connection into it. Email addresses of their service accounts. Empty for a managed cell, and then nothing is granted."
  type        = list(string)
  default     = []
}
