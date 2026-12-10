variable "name" {
  description = "The API's name, normally the cell's name with \"-api\" after it. It names the machine and the secret."
  type        = string
}

variable "cell" {
  description = "The cell this API runs next to, as the service knows it (LEDGER_NODE)."
  type        = string
}

variable "vm_size" {
  description = "The machine size."
  type        = string
  default     = "Standard_B1ms"
}

variable "image" {
  description = "The API image in the private registry, by digest. A tag is refused."
  type        = string

  validation {
    condition     = can(regex("@sha256:[0-9a-f]{64}$", var.image))
    error_message = "The image must be given by digest, like registry.example/repo/name@sha256:<64 hex digits>. Tags are refused."
  }
}

variable "operating_system_image_id" {
  description = "The Flatcar Container Linux image, as a resource id."
  type        = string
}

variable "location" {
  description = "The Azure region. It comes from modules/regions."
  type        = string
}

variable "resource_group_name" {
  description = "The resource group of the network."
  type        = string
}

variable "subnet_id" {
  description = "The private subnet the machine goes in."
  type        = string
}

variable "zone" {
  description = "The availability zone, 1, 2 or 3."
  type        = string
  default     = "1"

  validation {
    condition     = contains(["1", "2", "3"], var.zone)
    error_message = "The zone must be 1, 2 or 3."
  }
}

variable "registry_id" {
  description = "The private registry. The machine may pull from it."
  type        = string
}

variable "key_vault_id" {
  description = "The tenant's Key Vault. It holds the cell's API secret, which the machine may read."
  type        = string
}

variable "tenant_id" {
  description = "The Azure tenant that the machine's identity belongs to."
  type        = string
}

variable "disk_encryption_set_id" {
  description = "The disk encryption set that uses the tenant's Key Vault key."
  type        = string
}

variable "administrator_ssh_public_key" {
  description = "An SSH public key for the machine's operating system account. Sign-in by password is off."
  type        = string
}

variable "etcd_endpoints" {
  description = "The etcd client addresses, https only."
  type        = list(string)
}

variable "tags" {
  description = "Tags for every resource."
  type        = map(string)
  default     = {}
}

variable "trusted_proxy_cidrs" {
  description = "The ranges a gateway in front of this machine connects from (the edge subnets). The service believes the forwarded client address only from these, to limit sign-in for each address. None means it never reads the header."
  type        = list(string)
  default     = []
}

variable "public_address" {
  description = "Gives the machine a public address, for Azure Front Door's Standard tier, which cannot reach a private one (D-36). The API's network security group still lets only Front Door's service tag in, and the API checks the Front Door id (S-16f). False keeps the machine private."
  type        = bool
  default     = false
}

variable "front_door_id" {
  description = "The Azure Front Door profile's id (S-16f, D-36). The API then refuses a public request without it in X-Azure-FDID, so another Front Door customer cannot reach it through the shared service tag. Empty leaves the check off."
  type        = string
  default     = ""
}

variable "public_certificate" {
  description = "True when the secret holds public.crt and public.key for the public listener (S-16d, D-37). Azure Front Door checks the origin's certificate against public authorities, so the front's origin needs one."
  type        = bool
  default     = false
}

variable "migrate_database" {
  description = "Run `ledger-api migrate` once before the API starts (K-25). Off by default."
  type        = bool
  default     = false
}

variable "lakebase" {
  description = "True when the cell is Lakebase. The machine then also reads the cell's Databricks client secret, which lakebase-access-azure makes, and signs in to the project with it (K-24bd). Not a secret."
  type        = bool
  default     = false
}

variable "database_resource_id" {
  description = "The resource id of the cell's managed Azure database server, when the cell is managed. The machine's managed identity is then named as the one database principal that may sign in. Null for a self-hosted cell, which names none."
  type        = string
  default     = null
}

variable "database_role" {
  description = "The one database role the machine's identity signs in as. K-24cb makes it, for this identity's object id only."
  type        = string
  default     = "ledger_app"
}

variable "create_database_role" {
  description = "Runs the one-off step that makes a managed cell's application role from this machine (K-24cda). Off by default. While it is on, the machine's own identity is an administrator of the managed database server, and that is the only time it is. Needs database_resource_id. Switch it on for one apply and off again: a machine takes the setting only when it is replaced."
  type        = bool
  default     = false

  validation {
    condition     = !var.create_database_role || var.lakebase || var.database_resource_id != null
    error_message = "create_database_role needs the managed cell's database_resource_id, or a Lakebase cell, whose administrator's secret this module makes (K-24bo)."
  }
}

variable "node_identities" {
  description = "The identities of a self-hosted cell's database machines, which may read and write this cell's API secret and no other (K-19dc). The primary's first start writes the application role's connection into it. Object ids of their managed identities. Empty for a managed cell, and then nothing is granted."
  type        = list(string)
  default     = []
}
