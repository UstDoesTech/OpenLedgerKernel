# One small machine, on Flatcar Container Linux, that runs the API image next to a cell. It has a
# private address and no public one, and a disk encrypted with the tenant's key. Its service
# account may read the cell's one API secret and read the API image, and nothing else.
data "google_compute_zones" "this" {
  region = var.region
}

locals {
  zone     = sort(data.google_compute_zones.this.names)[0]
  registry = regex("^projects/(?P<project>[^/]+)/locations/(?P<location>[^/]+)/repositories/(?P<repository>[^/]+)$", var.registry_repository_id)
}

module "boot" {
  source = "../../api-boot"

  name             = var.name
  cell             = var.cell
  cloud            = "gcp"
  image            = var.image
  secret           = google_secret_manager_secret.api.id
  etcd_endpoints   = var.etcd_endpoints
  migrate_database = var.migrate_database

  trusted_proxy_cidrs = var.trusted_proxy_cidrs

  # The one-off role step (K-24cd). Off by default, and then there is no such unit.
  create_database_role = var.create_database_role
  administrator_secret = var.administrator_email == null ? "" : var.administrator_email
  application_role     = coalesce(one(google_sql_user.database[*].name), "")
}

resource "google_service_account" "api" {
  account_id   = var.name
  display_name = "API ${var.name}"
}

# The secret is made without a version. Whoever issues the certificates and tokens adds the
# values, so they are never in OpenTofu's state.
resource "google_secret_manager_secret" "api" {
  secret_id = "${var.name}-api"
  labels    = var.labels

  replication {
    user_managed {
      replicas {
        location = var.region

        customer_managed_encryption {
          kms_key_name = var.kms_key_id
        }
      }
    }
  }
}

resource "google_secret_manager_secret_iam_member" "api" {
  secret_id = google_secret_manager_secret.api.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.api.email}"
}

# The machine may read the API image from the registry, and nothing else there.
resource "google_artifact_registry_repository_iam_member" "reader" {
  project    = local.registry.project
  location   = local.registry.location
  repository = local.registry.repository
  role       = "roles/artifactregistry.reader"
  member     = "serviceAccount:${google_service_account.api.email}"
}

resource "google_compute_instance" "api" {
  # A change to the machine's shielded settings needs it stopped and started again. Without
  # this the provider refuses the change on a running machine.
  allow_stopping_for_update = true

  name         = var.name
  zone         = local.zone
  machine_type = var.machine_type
  labels       = var.labels

  metadata = {
    user-data              = module.boot.ignition
    block-project-ssh-keys = "true"
  }

  boot_disk {
    kms_key_self_link = var.kms_key_id

    initialize_params {
      image = var.operating_system_image
      type  = "pd-ssd"
    }
  }

  # No access_config block: the machine has no public address.
  network_interface {
    subnetwork = var.subnet_id
  }

  # Flatcar's public image for Google Cloud is not signed for Google's Secure Boot keys. With
  # Secure Boot on, the firmware refuses the disk ("Security Violation") and the machine never
  # starts. The virtual TPM and integrity monitoring stay on. Secure Boot comes back with an
  # image of our own that is signed for it.
  shielded_instance_config {
    enable_secure_boot          = false
    enable_vtpm                 = true
    enable_integrity_monitoring = true
  }

  service_account {
    email  = google_service_account.api.email
    scopes = ["cloud-platform"]
  }

  lifecycle {
    ignore_changes = [boot_disk[0].initialize_params[0].image, metadata["user-data"]]
  }
}

# A managed cell's database: the machine's own service account signs in with a short-lived IAM
# token (the service asks for one each time it connects, K-24a) as an IAM database user of one
# instance. The user and the grant are made only when the cell is managed, so a self-hosted cell's
# machine is unchanged. The user is the service account's name without the domain, which is how
# Cloud SQL names it. K-24cb makes its application role and gives it the ledger's schema.
data "google_project" "this" {
  count = var.database_resource_id == null ? 0 : 1
}

resource "google_sql_user" "database" {
  count = var.database_resource_id == null ? 0 : 1

  name     = trimsuffix(google_service_account.api.email, ".gserviceaccount.com")
  instance = var.database_resource_id
  type     = "CLOUD_IAM_SERVICE_ACCOUNT"
}

# Signing in with IAM needs this role, and it is limited to the one instance by a condition.
resource "google_project_iam_member" "database" {
  count = var.database_resource_id == null ? 0 : 1

  project = data.google_project.this[0].project_id
  role    = "roles/cloudsql.instanceUser"
  member  = "serviceAccount:${google_service_account.api.email}"

  condition {
    title      = "${var.name}-database"
    expression = "resource.type == \"sqladmin.googleapis.com/Instance\" && resource.name == \"projects/${data.google_project.this[0].project_id}/instances/${var.database_resource_id}\""
  }
}

# The rotation identity reads this one instance's server CA (K-24gb). Cloud SQL has no right on a single
# instance, so the right is a project binding with a condition on the instance, and it is made here, because
# the identities layer's applier may not set project IAM. The identity is made after this layer, so the
# binding waits for its email (a second apply, docs/credentialed-workflows.md). The roles are the ones
# infra/rotation-identity.json lists.
resource "google_project_iam_member" "rotation_database" {
  for_each = var.database_resource_id == null || var.rotation_identity_email == "" ? toset([]) : toset(jsondecode(file("${path.module}/../../../rotation-identity.json")).gcp.database_roles)

  project = data.google_project.this[0].project_id
  role    = each.value
  member  = "serviceAccount:${var.rotation_identity_email}"

  condition {
    title      = "${var.name}-rotation-reads-the-instance"
    expression = "resource.type == \"sqladmin.googleapis.com/Instance\" && resource.name == \"projects/${data.google_project.this[0].project_id}/instances/${var.database_resource_id}\""
  }
}

# The administrator's token, which the one-off role step makes with the machine's own service account
# (K-24cd). Cloud SQL has no password for the administrator, so the machine asks for a short-lived token
# for the administrator's service account, and the right to do that is on that one service account. It
# exists only while a person has switched the step on, and a machine takes the setting only when it is
# replaced. With the step off there is no such grant.
resource "google_service_account_iam_member" "administrator_token" {
  count = var.create_database_role ? 1 : 0

  service_account_id = "projects/${data.google_project.this[0].project_id}/serviceAccounts/${var.administrator_email}"
  role               = "roles/iam.serviceAccountTokenCreator"
  member             = "serviceAccount:${google_service_account.api.email}"
}

# A self-hosted cell's database machines may read this one secret and add a version to it, and
# nothing else here (K-19dc). A managed cell has no such machines, so nothing is granted.
resource "google_secret_manager_secret_iam_member" "database_node_reader" {
  for_each = toset(var.node_identities)

  secret_id = google_secret_manager_secret.api.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${each.value}"
}

resource "google_secret_manager_secret_iam_member" "database_node_writer" {
  for_each = toset(var.node_identities)

  secret_id = google_secret_manager_secret.api.id
  role      = "roles/secretmanager.secretVersionAdder"
  member    = "serviceAccount:${each.value}"
}
