# One cell in each cloud, self-hosted by default or the cloud's own managed PostgreSQL when
# var.cell_kind says so, or var.cell_kinds for one cloud on its own. The sizes are proving sizes, chosen to keep the bill low
# while the architecture is tested: shared-CPU machines. They run on CPU credits. Do not copy
# them into a production environment, where the module's size table applies (delete the
# machine_sizes lines).
# The one rule for each cloud's kind, shared with the workspace and Lakebase layers (modules/cell-kinds). It
# refuses Lakebase where it is not offered. A cloud whose kind is lakebase gets no cell module here: its
# project is made by the lakebase-<cloud> layer, in the workspace the workspace-<cloud> layer made, and this
# layer reads the project's host and port from that layer's state, so the credential that layer needs never
# comes here. Each cloud's cell is gated by its own kind alone, so changing one cloud's kind replaces that
# cell only. Every use of a kind below reads the checked value, so nothing is made before the check passes.
module "kinds" {
  source = "../../../modules/cell-kinds"

  geo        = local.geo
  cell_kind  = var.cell_kind
  cell_kinds = var.cell_kinds
}

resource "terraform_data" "kinds" {
  input = module.kinds.kinds

  lifecycle {
    precondition {
      condition     = module.kinds.kinds["gcp"] != "lakebase"
      error_message = "Lakebase is not run on Google Cloud: there is no workspace or Lakebase layer for it. Use self_hosted or managed for gcp."
    }
  }
}

locals {
  # Each cloud's kind: its own entry in cell_kinds, else cell_kind, checked. Every use below reads this.
  kinds = terraform_data.kinds.output

  aws_input = {
    subnet_ids                = local.network.aws.subnet_ids["cell"]
    subnet_cidrs              = local.plan.aws.subnets["cell"]
    security_group_ids        = [local.network.aws.security_group_ids["cell"], local.private_access.aws_client_security_group_id]
    kms_key_arn               = local.cell_first.aws.kms_key_arn
    image                     = terraform_data.image.output.aws
    operating_system_image_id = data.aws_ami.flatcar.id
    registry_repository_arn   = local.cell_first.aws.registry_repository_arn
    vpc_id                    = local.network.aws.vpc_id
    route_table_id            = local.network.aws.route_table_id
    region                    = module.regions.aws[0]
  }

  azure_input = {
    location                     = module.regions.azure[0]
    resource_group_name          = local.network.azure.resource_group_name
    subnet_ids                   = local.network.azure.subnet_ids["cell"]
    subnet_cidrs                 = local.plan.azure.subnets["cell"]
    private_dns_zone_id          = try(module.azure_dns[0].private_dns_zone_id, null)
    key_vault_key_id             = local.cell_first.azure.key_vault_key_id
    identity_id                  = local.cell_first.azure.identity_id
    disk_encryption_set_id       = local.cell_first.azure.disk_encryption_set_id
    key_vault_id                 = local.private_access.azure_key_vault_id
    administrator_ssh_public_key = var.administrator_ssh_public_key
    image                        = terraform_data.image.output.azure
    operating_system_image_id    = data.azurerm_image.flatcar.id
    registry_id                  = local.private_access.azure_registry_id
    virtual_network_id           = local.network.azure.network_id
    tenant_id                    = data.azurerm_client_config.current.tenant_id
    administrator                = local.cell_first.azure.administrator
  }

  gcp_input = {
    region                 = module.regions.gcp[0]
    network_id             = local.network.gcp.network_id
    subnet_ids             = local.network.gcp.subnet_ids["cell"]
    subnet_cidrs           = local.plan.gcp.subnets["cell"]
    kms_key_id             = local.cell_first.gcp.kms_key_id
    administrator_email    = local.cell_first.gcp.administrator_email
    image                  = terraform_data.image.output.gcp
    operating_system_image = data.google_compute_image.flatcar.self_link
    registry_repository_id = local.cell_first.gcp.registry_repository_id
  }
}

# The Lakebase layers' outputs, read only for a cloud whose kind is lakebase. A cloud that is not has no such
# state, and nothing is read.
data "terraform_remote_state" "lakebase" {
  for_each = toset([for cloud in ["aws", "azure"] : cloud if local.kinds[cloud] == "lakebase"])

  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/lakebase-${each.key}"
    region = module.regions.aws[0]
  }
}

locals {
  lakebase = { for cloud, state in data.terraform_remote_state.lakebase : cloud => state.outputs }
}

# Refuses a Lakebase cell whose layer made no project, or whose workspace does not say it uses Private Link
# and a customer-managed key. The lakebase layer refuses it too, through modules/postgres. This says it again
# here, in terms of what was read, so a stale or missing state fails with a plain message.
resource "terraform_data" "lakebase" {
  for_each = local.lakebase

  input = each.value.host

  lifecycle {
    precondition {
      condition     = each.value.host != null && each.value.project_id != null
      error_message = "The lakebase-${each.key} layer made no project. Apply it first, with this cloud's kind set to lakebase."
    }
    precondition {
      condition     = each.value.private_link == true && each.value.customer_managed_key == true
      error_message = "The lakebase-${each.key} layer says its workspace does not use both Private Link and a customer-managed key. Lakebase is not run without them."
    }
  }
}

module "cell_aws" {
  source = "../../../modules/postgres"
  count  = local.kinds["aws"] == "lakebase" ? 0 : 1

  name                 = "${local.slug}-aws-001"
  tenant               = local.tenant
  cloud                = "aws"
  provider_kind        = local.kinds["aws"]
  deletion_protection  = var.deletion_protection
  disposable           = local.disposable
  aws                  = local.aws_input
  reuse_private_access = true
  machine_sizes        = { aws = "t3.medium" }
}

module "cell_azure" {
  source = "../../../modules/postgres"
  count  = local.kinds["azure"] == "lakebase" ? 0 : 1

  name                 = "${local.slug}-azure-001"
  tenant               = local.tenant
  cloud                = "azure"
  provider_kind        = local.kinds["azure"]
  deletion_protection  = var.deletion_protection
  disposable           = local.disposable
  azure                = local.azure_input
  reuse_private_access = true
  machine_sizes        = { azure = "Standard_B1ms" }
}

module "cell_gcp" {
  source = "../../../modules/postgres"
  count  = local.kinds["gcp"] == "lakebase" ? 0 : 1

  name                 = "${local.slug}-gcp-001"
  tenant               = local.tenant
  cloud                = "gcp"
  provider_kind        = local.kinds["gcp"]
  deletion_protection  = var.deletion_protection
  disposable           = local.disposable
  generation           = local.generation
  gcp                  = local.gcp_input
  reuse_private_access = true
  machine_sizes        = { gcp = "e2-medium" }
}

# The managed forms need two things the cells do not make for themselves. Azure's private DNS
# zone for flexible servers, made once for the network. And Cloud SQL's service agent must be
# allowed to use the tenant's key, as the Compute Engine and Secret Manager agents are in the
# cell-first layer. Neither is made for self-hosted cells.
module "azure_dns" {
  source = "../../../modules/postgres/azure-dns"
  count  = local.kinds["azure"] == "managed" ? 1 : 0

  resource_group_name = local.network.azure.resource_group_name
  virtual_network_id  = local.network.azure.network_id
  name                = "${local.slug}-postgres"
  tags                = { tenant = local.tenant, managed_by = "opentofu" }
}

data "google_project" "current" {}

resource "google_kms_crypto_key_iam_member" "cloud_sql" {
  count = local.kinds["gcp"] == "managed" ? 1 : 0

  crypto_key_id = local.cell_first.gcp.kms_key_id
  role          = "roles/cloudkms.cryptoKeyEncrypterDecrypter"
  member        = "serviceAccount:service-${data.google_project.current.number}@gcp-sa-cloud-sql.iam.gserviceaccount.com"
}

# The cells were single modules before they were gated by kind. These keep the state of a cell that
# exists, so adding the count replaces nothing.
moved {
  from = module.cell_aws
  to   = module.cell_aws[0]
}

moved {
  from = module.cell_azure
  to   = module.cell_azure[0]
}

moved {
  from = module.cell_gcp
  to   = module.cell_gcp[0]
}
