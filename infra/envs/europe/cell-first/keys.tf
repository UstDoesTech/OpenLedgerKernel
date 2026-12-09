# The tenant's own encryption key in each cloud. No other tenant, and not the control plane,
# may use these keys, and this tenant's cells use no other key.

# AWS
resource "aws_kms_key" "cell" {
  description             = "Data and repository for tenant ${local.tenant}"
  enable_key_rotation     = true
  deletion_window_in_days = local.disposable ? 7 : 30
  tags                    = local.tags
}

resource "aws_kms_alias" "cell" {
  name          = "alias/ledger-${local.hyphen}"
  target_key_id = aws_kms_key.cell.key_id
}

# Azure: a key in the platform's Key Vault, an identity that may use that key and nothing else in
# the vault, and a disk encryption set for self-hosted nodes.
resource "azurerm_key_vault_key" "cell" {
  name         = "${local.name}-data"
  key_vault_id = data.terraform_remote_state.private_access.outputs.azure_key_vault_id
  key_type     = "RSA-HSM"
  key_size     = 3072
  key_opts     = ["decrypt", "encrypt", "sign", "unwrapKey", "verify", "wrapKey"]
  tags         = local.tags
}

resource "azurerm_user_assigned_identity" "cell" {
  name                = "${local.name}-data"
  resource_group_name = data.terraform_remote_state.network.outputs.azure.resource_group_name
  location            = module.regions.azure[0]
  tags                = local.tags
}

resource "azurerm_role_assignment" "cell_identity_key" {
  scope                = azurerm_key_vault_key.cell.resource_versionless_id
  role_definition_name = "Key Vault Crypto Service Encryption User"
  principal_id         = azurerm_user_assigned_identity.cell.principal_id
}

resource "azurerm_disk_encryption_set" "cell" {
  name                      = "${local.name}-disks"
  resource_group_name       = data.terraform_remote_state.network.outputs.azure.resource_group_name
  location                  = module.regions.azure[0]
  key_vault_key_id          = azurerm_key_vault_key.cell.versionless_id
  auto_key_rotation_enabled = true
  tags                      = local.tags

  identity {
    type = "SystemAssigned"
  }
}

resource "azurerm_role_assignment" "cell_disk_key" {
  scope                = azurerm_key_vault_key.cell.resource_versionless_id
  role_definition_name = "Key Vault Crypto Service Encryption User"
  principal_id         = azurerm_disk_encryption_set.cell.identity[0].principal_id
}

# Google Cloud: a key ring and key in the region, which the Compute Engine and Secret Manager
# service agents may use, for the tenant's disks and its certificate and administrator secrets.
# Key rings and keys in Google Cloud cannot be deleted and their names cannot be used again, so a
# disposable environment gets a new ring name each time it is made.
# FROZEN COPY. The estate being destroyed was made before disposable environments got a new key ring
# name each time, so its state holds the plain ring and the one protected key. This copy only destroys,
# so it keeps those names and drops the protection. Google Cloud never deletes a ring or a key: the
# destroy removes the key's versions and forgets both.
locals {
  gcp_disposable = false
}

resource "terraform_data" "gcp_generation" {
  count = local.gcp_disposable ? 1 : 0

  input = formatdate("YYMMDDhhmm", timestamp())

  lifecycle {
    ignore_changes = [input]
  }
}

resource "google_kms_key_ring" "cell" {
  name     = local.gcp_disposable ? "${local.hyphen}-${terraform_data.gcp_generation[0].output}" : local.hyphen
  location = module.regions.gcp[0]
}

# The key is made twice over, once with protection against destroy and once without, because that
# setting cannot depend on a value. Exactly one of them exists.
resource "google_kms_crypto_key" "cell" {
  count = local.gcp_disposable ? 0 : 1

  name            = "cell"
  key_ring        = google_kms_key_ring.cell.id
  rotation_period = "7776000s"
  labels          = local.tags

}

moved {
  from = google_kms_crypto_key.cell
  to   = google_kms_crypto_key.cell[0]
}

resource "google_kms_crypto_key" "cell_disposable" {
  count = local.gcp_disposable ? 1 : 0

  name            = "cell"
  key_ring        = google_kms_key_ring.cell.id
  rotation_period = "7776000s"
  labels          = local.tags
}

locals {
  gcp_key_id = one(concat(google_kms_crypto_key.cell[*].id, google_kms_crypto_key.cell_disposable[*].id))
}

resource "google_kms_crypto_key_iam_member" "agents" {
  for_each = {
    compute        = "serviceAccount:service-${data.google_project.current.number}@compute-system.iam.gserviceaccount.com"
    secret_manager = "serviceAccount:service-${data.google_project.current.number}@gcp-sa-secretmanager.iam.gserviceaccount.com"
  }

  crypto_key_id = local.gcp_key_id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = each.value
}
