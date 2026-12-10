variable "name" {
  description = "The API's name. It names the container and the unit."
  type        = string
}

variable "cell" {
  description = "The cell this API runs next to, as the service knows it (LEDGER_NODE), for example \"aws-lon-03\". Lower-case letters, digits and hyphens."
  type        = string

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,40}$", var.cell))
    error_message = "A cell name is lower-case letters, digits and hyphens, starting with a letter."
  }
}

variable "cloud" {
  description = "The cloud the machine runs in: aws, azure or gcp. It picks how the machine signs in to the private registry and reads its secret."
  type        = string

  validation {
    condition     = contains(["aws", "azure", "gcp"], var.cloud)
    error_message = "The cloud must be aws, azure or gcp."
  }
}

variable "image" {
  description = "The API image, in the private registry, by digest: registry.example/repo/name@sha256:<64 hex digits>. A tag is refused, because a tag can change under a running cell."
  type        = string

  validation {
    condition     = can(regex("^[a-z0-9]([a-z0-9.-]*[a-z0-9])?(:[0-9]+)?(/[a-z0-9._-]+)+@sha256:[0-9a-f]{64}$", var.image))
    error_message = "The image must be given by digest, like registry.example/repo/name@sha256:<64 hex digits>. Tags are refused."
  }
}

variable "secret" {
  description = "The cloud secret that holds this cell's API secrets, as a JSON object with one entry for each file. It is a reference: the machine reads the contents with its own identity at boot, and they never pass through OpenTofu."
  type        = string
}

variable "etcd_endpoints" {
  description = "The etcd client addresses, https only, for example [\"https://10.0.0.1:2379\"]. Addresses, not credentials."
  type        = list(string)

  validation {
    condition     = length(var.etcd_endpoints) > 0 && alltrue([for e in var.etcd_endpoints : can(regex("^https://[^\\s,]+$", e))])
    error_message = "Give at least one etcd address, each starting with https://. etcd here requires TLS."
  }
}

variable "etcd_prefix" {
  description = "The control plane's key prefix in etcd."
  type        = string
  default     = "/ledger"

  validation {
    condition     = can(regex("^/[A-Za-z0-9/_-]*$", var.etcd_prefix))
    error_message = "The prefix starts with a slash and has no spaces."
  }
}

variable "public_port" {
  description = "The port for customers' calls. The service serves TLS on it."
  type        = number
  default     = 8443
}

variable "internal_port" {
  description = "The port for other cells' calls. The service serves mutual TLS on it."
  type        = number
  default     = 8444
}

variable "aws_region" {
  description = "For AWS: the region of the container registry, which the machine signs in to."
  type        = string
  default     = null
}

variable "azure_tenant_id" {
  description = "For Azure: the tenant that the machine's identity belongs to."
  type        = string
  default     = null
}

variable "trusted_proxy_cidrs" {
  description = "Ranges whose forwarded client address the service believes (LEDGER_TRUSTED_PROXIES). None leaves it unset, so the header is never read."
  type        = list(string)
  default     = []
}

variable "front_door_id" {
  description = "The id of the Azure Front Door profile in front of the public listener (LEDGER_FRONT_DOOR_ID, S-16f). The service then refuses a public request that does not carry it in X-Azure-FDID. Empty leaves the check off. It identifies a profile and is not a credential."
  type        = string
  default     = ""

  validation {
    condition     = var.front_door_id == "" || can(regex("^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$", var.front_door_id))
    error_message = "front_door_id is a GUID, or empty."
  }
}

variable "public_certificate" {
  description = "True when the cell's secret holds public.crt and public.key, a certificate chain and key for the public listener alone (S-16d, D-37). The service then shows that certificate on the public port and keeps the cell's own on the internal port. False leaves the public port showing the cell's certificate."
  type        = bool
  default     = false
}

variable "migrate_database" {
  description = "Makes a one-off unit run `ledger-api migrate` before the API starts, so the cell's ledger schema is applied from inside the network (K-25). Off by default: with it off there is no such unit and the API only checks that the schema is there. It uses the role in db.conn, so switch it on only for the time it takes, and see docs/runbooks/applying-the-ledger-schema.md."
  type        = bool
  default     = false
}

variable "create_database_role" {
  description = "Makes a one-off unit run `ledger-api managed-role` before the schema step and the API start, so a managed cell's application role is made from inside the network (K-24cc). Off by default: with it off there is no such unit, no fetch of the administrator's credential and no change to the other units. AWS, Google Cloud and Azure (K-24cd, K-24cda). Switch it on for one apply and off again: a machine takes it only when it is replaced, and while it is on the machine can read the administrator's secret (AWS) make a token for the administrator (Google Cloud) or is itself the administrator (Azure). See docs/runbooks/applying-the-ledger-schema.md."
  type        = bool
  default     = false

  validation {
    condition     = !var.create_database_role || contains(["aws", "gcp", "azure"], var.cloud)
    error_message = "Only an AWS, Google Cloud or Azure cell can have its application role made this way."
  }
}

variable "administrator_secret" {
  description = "The reference to the managed database's administrator, which the one-off unit uses with the machine's own identity: its secret on AWS, its service account's email on Google Cloud, its own name on Azure. For a Lakebase cell it is the cloud secret that holds the project administrator's two files, admin-oauth.json and admin.conn (K-24bo). Needed when create_database_role is on, and never given otherwise. It is a reference, not the credential."
  type        = string
  default     = ""

  validation {
    condition     = !var.create_database_role || var.administrator_secret != ""
    error_message = "create_database_role needs administrator_secret."
  }
}

variable "application_role" {
  description = "Google Cloud only: the IAM database user the infrastructure made for this machine's service account (name@project.iam), which the one-off role step finds and limits (K-24cd). Passed to the step as LEDGER_APPLICATION_ROLE. Empty everywhere else, where the role has its default name. A name, not a credential."
  type        = string
  default     = ""
}

variable "databricks_secret" {
  description = "A Lakebase cell only: the cloud secret that holds the one entry db-oauth.json, which the service signs in to the project with (K-24bd). It is a reference: the machine reads the contents with its own identity, and they never pass through OpenTofu on this side. Empty for any other cell, which then has no such fetch."
  type        = string
  default     = ""
}
