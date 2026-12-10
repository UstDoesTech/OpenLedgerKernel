# Google Cloud: what the Flatcar image import needs (I-01sd). The `publish-images` workflow, given
# the image `flatcar-gcp`, takes the pinned Flatcar disk file from this repository's release, puts
# it in the bucket below and makes a Compute Engine image from it, stored in the geo's UK region.
# The Google Cloud layers start their machines from that image, so they use a file checked against
# a pinned sha256 and not an image in someone else's project. Nothing here is a secret.
locals {
  # Bucket names are shared by every project, so the project id keeps this one unique.
  flatcar_gcp_bucket = "ledger-${local.geo}-flatcar-import-${data.google_project.current.project_id}"
}

resource "google_storage_bucket" "flatcar_import" {
  name          = local.flatcar_gcp_bucket
  location      = module.regions.gcp[0]
  storage_class = "STANDARD"
  force_destroy = local.disposable

  # Private: no object can be made public, and access is by IAM alone. Objects are encrypted at
  # rest with Google-managed keys, which cannot be turned off.
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"

  # Deleted files are not kept: the disk file is a public image and the workflow removes it itself.
  soft_delete_policy {
    retention_duration_seconds = 0
  }

  # The disk file is only needed while Compute Engine reads it. The image is the copy that is kept.
  lifecycle_rule {
    condition {
      age = 7
    }

    action {
      type = "Delete"
    }
  }

  lifecycle_rule {
    condition {
      age = 1
    }

    action {
      type = "AbortIncompleteMultipartUpload"
    }
  }

  labels = { managed_by = "opentofu", component = "flatcar-import" }
}
