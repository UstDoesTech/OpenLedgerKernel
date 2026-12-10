# Azure: what the Flatcar image import needs (I-01sc). The `publish-images` workflow, given the
# image `flatcar-azure`, takes the pinned Flatcar VHD from this repository's release, puts it in the
# container below, makes a managed disk from it and a managed image from the disk, in the resource
# group below. The Azure layers start their machines from that image, so they use a file checked
# against a pinned sha256 and not an image from someone else's publisher. Nothing here is a secret.
locals {
  # Storage account names are shared by every Azure customer, so a short hash of the subscription
  # keeps this one unique. It is lower-case letters and digits, 3 to 24 of them.
  flatcar_azure_rg      = "ledger-${local.geo}-images"
  flatcar_azure_account = "lgflatcar${substr(sha256(var.azure_subscription_id), 0, 10)}"
  flatcar_azure_tags    = { managed_by = "opentofu", component = "flatcar-import", ledger_environment = local.env_name }
}

resource "azurerm_resource_group" "flatcar_images" {
  name     = local.flatcar_azure_rg
  location = module.regions.azure[0]
  tags     = local.flatcar_azure_tags
}

resource "azurerm_storage_account" "flatcar_import" {
  name                = local.flatcar_azure_account
  resource_group_name = azurerm_resource_group.flatcar_images.name
  location            = azurerm_resource_group.flatcar_images.location

  account_kind             = "StorageV2"
  account_tier             = "Standard"
  account_replication_type = "LRS"

  # Private: no anonymous reads, no account keys (so no key can leak), only Microsoft Entra
  # sign-in over TLS 1.2 or later. The data is encrypted twice, once by the platform and once by
  # the service, with Microsoft-managed keys.
  allow_nested_items_to_be_public   = false
  shared_access_key_enabled         = false
  default_to_oauth_authentication   = true
  https_traffic_only_enabled        = true
  min_tls_version                   = "TLS1_2"
  infrastructure_encryption_enabled = true
  cross_tenant_replication_enabled  = false

  tags = local.flatcar_azure_tags
}

resource "azurerm_storage_container" "flatcar_import" {
  name                  = "flatcar"
  storage_account_id    = azurerm_storage_account.flatcar_import.id
  container_access_type = "private"
}

# There is no expiry rule. The disk file has to be a page blob, which storage lifecycle rules do
# not cover, so the workflow removes it itself at the end of every run, and the container is empty
# between runs.
