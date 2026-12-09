# A repository of the tenant's own for the PostgreSQL node image, in each cloud that makes one.
# Tags cannot change. Azure needs no resource: its registry makes the repository on first push, at
# the address given in the outputs.

resource "aws_ecr_repository" "postgres" {
  name                 = "${local.tenant}/postgres"
  force_delete         = local.disposable
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "KMS"
    kms_key         = aws_kms_key.cell.arn
  }

  tags = local.tags
}

resource "google_artifact_registry_repository" "postgres" {
  location      = module.regions.gcp[0]
  repository_id = "${local.hyphen}-postgres"
  format        = "DOCKER"
  description   = "The PostgreSQL node image for ${local.tenant}"
  labels        = local.tags

  docker_config {
    immutable_tags = true
  }
}

# The API image has repositories of the same kind, so the machines next to a tenant's cells pull
# it from the tenant's own. Its digest is the manifest's (infra/images.json), so no variable
# carries it and nothing can differ from what was published.
resource "aws_ecr_repository" "api" {
  name                 = "${local.tenant}/api"
  force_delete         = local.disposable
  image_tag_mutability = "IMMUTABLE"

  image_scanning_configuration {
    scan_on_push = true
  }

  encryption_configuration {
    encryption_type = "KMS"
    kms_key         = aws_kms_key.cell.arn
  }

  tags = local.tags
}

resource "google_artifact_registry_repository" "api" {
  location      = module.regions.gcp[0]
  repository_id = "${local.hyphen}-api"
  format        = "DOCKER"
  description   = "The API image for ${local.tenant}"
  labels        = local.tags

  docker_config {
    immutable_tags = true
  }
}
