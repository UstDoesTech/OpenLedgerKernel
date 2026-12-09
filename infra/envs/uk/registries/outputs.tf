output "aws_repository_url" {
  description = "The AWS repository's address, without a tag or digest."
  value       = aws_ecr_repository.etcd.repository_url
}

output "aws_repository_arn" {
  description = "The AWS repository, for the control plane layer's pull rights."
  value       = aws_ecr_repository.etcd.arn
}

output "gcp_repository_id" {
  description = "The Google Cloud repository's full id, for the control plane layer's pull rights."
  value       = google_artifact_registry_repository.etcd.id
}

output "gcp_repository_name" {
  description = "The Google Cloud repository's short name, used in image addresses."
  value       = google_artifact_registry_repository.etcd.repository_id
}

output "etcd_repositories" {
  description = "Where to copy the etcd image to, in each cloud (no tag or digest)."
  value = {
    aws   = aws_ecr_repository.etcd.repository_url
    azure = "${data.terraform_remote_state.private_access.outputs.azure_registry_login_server}/etcd"
    gcp   = "${module.regions.gcp[0]}-docker.pkg.dev/${data.google_project.current.project_id}/${google_artifact_registry_repository.etcd.repository_id}/etcd"
  }
}

output "flatcar_import" {
  description = "Where the Flatcar disk file is put for EC2 to import (I-01sb), and the region it is in. The bucket's name holds the account number, so nothing prints it."
  value = {
    bucket = aws_s3_bucket.flatcar_import.bucket
    region = module.regions.aws[0]
  }
}

output "flatcar_import_azure" {
  description = "Where the Flatcar VHD is put for Azure to make a managed image from (I-01sc), and the image's resource group and region. The names hold a hash of the subscription, so nothing prints them."
  value = {
    resource_group  = azurerm_resource_group.flatcar_images.name
    storage_account = azurerm_storage_account.flatcar_import.name
    container       = azurerm_storage_container.flatcar_import.name
    location        = azurerm_resource_group.flatcar_images.location
  }
}

output "flatcar_import_gcp" {
  description = "Where the Flatcar disk file is put for Compute Engine to make an image from (I-01sd), and its region. The bucket's name holds the project id, so nothing prints it."
  value = {
    bucket   = google_storage_bucket.flatcar_import.name
    location = google_storage_bucket.flatcar_import.location
  }
}
