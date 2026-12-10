# The API machines of the Europe environment: one small machine next to each of the first
# tenant's database cells, in each cloud, from modules/api. It reads the networks, private
# access, control plane and cell-first layers from state. The machines have private addresses
# only, in the api tier. They reach their own cell's database, etcd and the other cells'
# machines over the flows in infra/flows.json, and nothing else. The image's digest is the
# manifest's (infra/images.json), and the layer stops if the cell-first layer holds a different
# one. The secrets the machines read are made empty here; a person fills them (see
# docs/runbooks/first-entry.md). Nothing in this layer is a secret.
locals {
  geo = jsondecode(file("${path.module}/../deployment.json")).geo
}

module "regions" {
  source = "../../../modules/regions"
  geo    = local.geo
}

module "address_plan" {
  source = "../../../modules/address-plan"
  geo    = local.geo
}

provider "aws" {
  region = module.regions.aws[0]

  default_tags {
    tags = { ledger_environment = local.env_name }
  }
}

provider "azurerm" {
  features {
    key_vault {
      # The platform vault is purge-protected, because a customer-managed key needs that. So Down
      # soft-deletes the vault and what is in it, and the next Up recovers them by name.
      purge_soft_delete_on_destroy          = false
      purge_soft_deleted_keys_on_destroy    = false
      purge_soft_deleted_secrets_on_destroy = false
      recover_soft_deleted_key_vaults       = true
      recover_soft_deleted_keys             = true
      recover_soft_deleted_secrets          = true
    }
  }
  subscription_id = var.azure_subscription_id

  # The plan identity only reads, so it cannot register resource providers. A person registers
  # them once, by hand (see infra/envs/README.md).
  resource_provider_registrations = "none"
}

provider "google" {
  region = module.regions.gcp[0]

  default_labels = { ledger_environment = local.env_name }
}

data "terraform_remote_state" "network" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/network"
    region = module.regions.aws[0]
  }
}

data "terraform_remote_state" "private_access" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/private-access"
    region = module.regions.aws[0]
  }
}

data "terraform_remote_state" "control_plane" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/control-plane"
    region = module.regions.aws[0]
  }
}

data "terraform_remote_state" "cell_first" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/cell-first"
    region = module.regions.aws[0]
  }
}

# The cells layer says whether each cell is managed and, if so, names its cluster, so that the
# AWS machine may sign in to that one cluster (K-24ba). Apply cells before this layer.
data "terraform_remote_state" "cells" {
  backend = "s3"
  config = {
    bucket = var.state_bucket
    key    = "${local.geo}/cells"
    region = module.regions.aws[0]
  }
}

data "azurerm_client_config" "current" {}

locals {
  images  = jsondecode(file("${path.module}/../../../images.json"))
  flatcar = local.images.flatcar
  api     = local.images.api

  flatcar_dashed = replace(local.flatcar.version, ".", "-")

  network        = data.terraform_remote_state.network.outputs
  private_access = data.terraform_remote_state.private_access.outputs
  control_plane  = data.terraform_remote_state.control_plane.outputs
  cell_first     = data.terraform_remote_state.cell_first.outputs
  cells          = data.terraform_remote_state.cells.outputs.cells
  plan           = module.address_plan

  # The tenant comes from the cell-first layer, so that these machines and the cells they sit
  # next to are one tenant's. The cells layer names its cells "<slug>-<cloud>-001", and the
  # service must be told the same name.
  tenant = local.cell_first.tenant
  slug   = trimprefix(local.tenant, "ten_")

  etcd_endpoints = tolist(local.control_plane.endpoints)
}

# The cell-first layer builds the image addresses from the manifest's digest. If it was applied
# before the manifest changed, it holds another one, and no machine may take it.
resource "terraform_data" "image" {
  # The machines take their image addresses from here, so none is made until the check passes.
  input = {
    aws   = local.cell_first.api.aws.image
    azure = local.cell_first.api.azure.image
    gcp   = local.cell_first.api.gcp.image
  }

  lifecycle {
    precondition {
      condition = alltrue([
        endswith(local.cell_first.api.aws.image, "@${local.api.digest}"),
        endswith(local.cell_first.api.azure.image, "@${local.api.digest}"),
        endswith(local.cell_first.api.gcp.image, "@${local.api.digest}"),
      ])
      error_message = "The cell-first layer holds a different API image digest from infra/images.json. Apply cell-first again, then publish the image with publish-images."
    }
  }
}

# Flatcar's images, for the release pinned in the manifest: AWS from this account's own import (I-01sb), as the cells do.
data "aws_ami" "flatcar" {
  owners      = ["self"]
  most_recent = true

  filter {
    name   = "name"
    values = ["ledger-flatcar-${local.flatcar.channel}-${local.flatcar.version}"]
  }

  filter {
    name   = "architecture"
    values = ["x86_64"]
  }
}

# Flatcar in Azure: the managed image this subscription made from the pinned release file (I-01sc),
# found by the name and group the registries layer fixes. Made by running publish-images with
# flatcar-azure after the registries layer is applied.
data "azurerm_image" "flatcar" {
  name                = "ledger-flatcar-${local.flatcar.channel}-${local.flatcar.version}"
  resource_group_name = "ledger-${local.geo}-images"
}

# Flatcar in Google Cloud: the image this project made from the pinned release file (I-01sd), found
# by its own name. Made by running publish-images with flatcar-gcp after the registries layer is
# applied. It is in this layer's own project, so there is no project to name.
data "google_compute_image" "flatcar" {
  name = "ledger-flatcar-${local.flatcar.channel}-${local.flatcar_dashed}"
}

locals {
  # The identities of each self-hosted cell's database machines, which may write that cell's API
  # secret (K-19dc). A managed or Lakebase cell has no nodes, so its list is empty and nothing is granted.
  node_identities = { for cloud in ["aws", "azure", "gcp"] : cloud => [for n in try(local.cells[cloud].nodes, []) : n.identity] }

  # The machines are small. The proving environment holds no real traffic.
  names = {
    aws   = "${local.slug}-aws-001"
    azure = "${local.slug}-azure-001"
    gcp   = "${local.slug}-gcp-001"
  }
}

# The way in from the internet for the load balancer (D-22, K-23a): an internet gateway and a route
# table for the edge subnets only. Off until the load balancer's module (K-23b) turns it on, so
# nothing about the network changes by adding this.
module "edge_aws" {
  source = "../../../modules/edge-aws"
  count  = var.edge_enabled ? 1 : 0

  name       = "${local.names.aws}-api"
  vpc_id     = local.network.aws.vpc_id
  subnet_ids = local.network.aws.subnet_ids["edge"]
  tags       = { managed_by = "opentofu", component = "edge", tenant = local.tenant }
}

# The load balancer in front of the AWS API (D-22, K-23b). Off until the owner gives a name. It is
# made in two steps: first the certificate, whose DNS record is printed, then, with
# certificate_validated true, the load balancer. See docs/runbooks/exposing-the-api-in-aws.md.
module "front_aws" {
  source = "../../../modules/api-front-aws"
  count  = var.front_domain_name != "" ? 1 : 0

  name                   = "${local.names.aws}-api"
  vpc_id                 = local.network.aws.vpc_id
  edge_subnet_ids        = local.network.aws.subnet_ids["edge"]
  edge_security_group_id = local.network.aws.security_group_ids["edge"]
  api_security_group_id  = local.network.aws.security_group_ids["api"]
  api_port               = local.client_port
  target_instance_id     = module.api_aws.instance_id
  domain_name            = var.front_domain_name
  certificate_validated  = var.certificate_validated
  internet_gateway_id    = try(module.edge_aws[0].internet_gateway_id, "")
  edge_client_cidrs      = var.edge_client_cidrs
  open_to_internet       = var.open_to_internet
  tags                   = { managed_by = "opentofu", component = "api-front", tenant = local.tenant }
}

# The load balancer in front of the Google Cloud API (D-30, I-06a). Off until front_gcp_enabled is true
# and a name is given. The address is reserved here, apart from the module, so the API can be told it is
# a proxy: Google adds the load balancer's own address to X-Forwarded-For, and the service must skip it to
# find the caller. Like the AWS front it is made in two steps (docs/runbooks/public-name.md).
locals {
  front_gcp = var.front_gcp_enabled && var.front_domain_name != ""

  # Google's front ends and health checks, and the front's own address.
  front_gcp_proxies = local.front_gcp ? concat(["35.191.0.0/16", "130.211.0.0/22"], ["${google_compute_global_address.front_gcp[0].address}/32"]) : []
}

resource "google_compute_global_address" "front_gcp" {
  count = local.front_gcp ? 1 : 0

  name         = "${local.names.gcp}-api-front"
  address_type = "EXTERNAL"
  ip_version   = "IPV4"
}

module "front_gcp" {
  source = "../../../modules/api-front-gcp"
  count  = local.front_gcp ? 1 : 0

  name                      = "${local.names.gcp}-api"
  network_name              = local.network.gcp.network_name
  api_service_account_email = module.api_gcp.service_account_email
  instance_self_link        = module.api_gcp.instance_self_link
  zone                      = module.api_gcp.zone
  api_port                  = local.client_port
  address                   = google_compute_global_address.front_gcp[0].address
  domain_name               = var.front_domain_name
  certificate_validated     = var.front_gcp_certificate_validated
  client_cidrs              = var.edge_client_cidrs
  open_to_internet          = var.open_to_internet
  labels                    = { managed_by = "opentofu", component = "api-front", tenant = replace(local.tenant, "_", "-") }
}

# Azure Front Door in front of the Azure API (D-35, D-36, S-16a to S-16f). It replaces the Application Gateway,
# which has no post-quantum key exchange. Off until front_azure_enabled is true and a name is given. It is made
# in two steps: with front_azure_certificate_ready false it makes nothing, so the renewal workflow can put the
# certificate in the vault first (D-31, I-06c, S-16c, S-16e). The API machine gets a public address that only
# Front Door's service tag can reach, shows the public certificate (D-37) and checks the Front Door id.
#
# The old gateway is kept behind front_azure_gateway_enabled while the name moves over, so the answers for the
# name never have a gap, and is removed by turning that off once Front Door is serving
# (docs/runbooks/public-name.md).
locals {
  front_azure         = var.front_azure_enabled && var.front_domain_name != ""
  front_azure_gateway = var.front_azure_gateway_enabled && var.front_domain_name != ""
}

# Turning the whole internet on without the ranges Front Door connects from would let one address's sign-in
# failures lock out everyone, because the service would see Front Door's address for every caller (K-23d).
resource "terraform_data" "front_azure_guard" {
  count = local.front_azure && var.open_to_internet ? 1 : 0

  lifecycle {
    precondition {
      condition     = length(var.front_azure_proxy_cidrs) > 0
      error_message = "open_to_internet with Azure Front Door needs front_azure_proxy_cidrs: Front Door's published backend ranges."
    }
  }
}

module "front_azure_door" {
  source = "../../../modules/api-front-azure-door"
  count  = local.front_azure ? 1 : 0

  name                            = "${local.names.azure}-api"
  resource_group_name             = local.network.azure.resource_group_name
  origin_host_name                = module.api_azure.public_address
  origin_host_header              = var.front_domain_name
  api_port                        = local.client_port
  api_network_security_group_name = local.network.azure.network_security_group_names["api"]
  api_subnet_cidrs                = local.plan.azure.subnets["api"]
  key_vault_id                    = local.private_access.azure_key_vault_id
  key_vault_certificate_name      = var.front_azure_certificate_name
  key_vault_certificate_id        = "https://${local.private_access.azure_key_vault_name}.vault.azure.net/certificates/${var.front_azure_certificate_name}"
  domain_name                     = var.front_domain_name
  certificate_ready               = var.front_azure_certificate_ready
  client_cidrs                    = var.edge_client_cidrs
  open_to_internet                = var.open_to_internet
  tags                            = { managed_by = "opentofu", component = "api-front", tenant = local.tenant }
}

# The Application Gateway that Front Door replaces. Kept only until the name has moved (see above).
module "front_azure" {
  source = "../../../modules/api-front-azure"
  count  = local.front_azure_gateway ? 1 : 0

  name                             = "${local.names.azure}-api"
  location                         = module.regions.azure[0]
  resource_group_name              = local.network.azure.resource_group_name
  edge_subnet_id                   = local.network.azure.subnet_ids["edge"][0]
  edge_subnet_cidrs                = local.plan.azure.subnets["edge"]
  api_subnet_cidrs                 = local.plan.azure.subnets["api"]
  edge_network_security_group_name = local.network.azure.network_security_group_names["edge"]
  api_network_security_group_name  = local.network.azure.network_security_group_names["api"]
  api_address                      = module.api_azure.address
  api_port                         = local.client_port
  key_vault_id                     = local.private_access.azure_key_vault_id
  domain_name                      = var.front_domain_name
  certificate_ready                = var.front_azure_certificate_ready
  backend_root_certificate         = var.front_azure_backend_root_certificate
  backend_host_name                = var.front_azure_backend_host_name
  client_cidrs                     = var.edge_client_cidrs
  open_to_internet                 = var.open_to_internet
  tags                             = { managed_by = "opentofu", component = "api-front", tenant = local.tenant }
}

module "api_aws" {
  source = "../../../modules/api/aws"

  disposable                = local.disposable
  name                      = "${local.names.aws}-api"
  cell                      = local.names.aws
  image                     = terraform_data.image.output.aws
  operating_system_image_id = data.aws_ami.flatcar.id
  registry_repository_arn   = local.cell_first.api.aws.registry_repository_arn
  region                    = module.regions.aws[0]
  subnet_id                 = local.network.aws.subnet_ids["api"][0]
  security_group_ids        = [local.network.aws.security_group_ids["api"], local.private_access.aws_client_security_group_id]
  kms_key_arn               = local.cell_first.aws.kms_key_arn
  etcd_endpoints            = local.etcd_endpoints
  trusted_proxy_cidrs       = local.plan.aws.subnets["edge"]
  create_database_role      = var.create_database_role
  administrator_secret_arn  = try(local.cells["aws"].kind == "managed" ? local.cells["aws"].secret_ref : null, null)
  database_resource_id      = try(local.cells["aws"].kind == "managed" ? local.cells["aws"].database_resource_id : null, null)
  lakebase                  = try(local.cells["aws"].kind == "lakebase", false)
  node_identities           = local.node_identities["aws"]
  tags                      = { managed_by = "opentofu", component = "api", tenant = local.tenant }
  migrate_database          = var.migrate_database
}

module "api_azure" {
  source = "../../../modules/api/azure"

  name                         = "${local.names.azure}-api"
  cell                         = local.names.azure
  image                        = terraform_data.image.output.azure
  operating_system_image_id    = data.azurerm_image.flatcar.id
  location                     = module.regions.azure[0]
  resource_group_name          = local.network.azure.resource_group_name
  subnet_id                    = local.network.azure.subnet_ids["api"][0]
  registry_id                  = local.private_access.azure_registry_id
  key_vault_id                 = local.private_access.azure_key_vault_id
  lakebase                     = try(local.cells["azure"].kind == "lakebase", false)
  node_identities              = local.node_identities["azure"]
  database_resource_id         = try(local.cells["azure"].kind == "managed" ? local.cells["azure"].database_resource_id : null, null)
  create_database_role         = var.create_database_role
  tenant_id                    = data.azurerm_client_config.current.tenant_id
  disk_encryption_set_id       = local.cell_first.azure.disk_encryption_set_id
  administrator_ssh_public_key = var.administrator_ssh_public_key
  trusted_proxy_cidrs          = concat(local.front_azure_gateway ? local.plan.azure.subnets["edge"] : [], local.front_azure ? var.front_azure_proxy_cidrs : [])
  public_address               = local.front_azure
  public_certificate           = local.front_azure && var.front_azure_certificate_ready
  front_door_id                = local.front_azure ? module.front_azure_door[0].front_door_id : ""
  etcd_endpoints               = local.etcd_endpoints
  tags                         = { managed_by = "opentofu", component = "api", tenant = local.tenant }
  migrate_database             = var.migrate_database
}

module "api_gcp" {
  source = "../../../modules/api/gcp"

  name                    = "${local.names.gcp}-api"
  cell                    = local.names.gcp
  image                   = terraform_data.image.output.gcp
  operating_system_image  = data.google_compute_image.flatcar.self_link
  region                  = module.regions.gcp[0]
  subnet_id               = local.network.gcp.subnet_ids["api"][0]
  kms_key_id              = local.cell_first.gcp.kms_key_id
  registry_repository_id  = local.cell_first.api.gcp.registry_repository_id
  etcd_endpoints          = local.etcd_endpoints
  database_resource_id    = try(local.cells["gcp"].kind == "managed" ? local.cells["gcp"].database_resource_id : null, null)
  create_database_role    = var.create_database_role
  node_identities         = local.node_identities["gcp"]
  trusted_proxy_cidrs     = local.front_gcp_proxies
  administrator_email     = try(local.cells["gcp"].kind == "managed" ? trimprefix(local.cells["gcp"].secret_ref, "gcp-iam:") : null, null)
  rotation_identity_email = var.rotation_identity_email
  labels                  = { managed_by = "opentofu", component = "api", tenant = replace(local.tenant, "_", "-") }
  migrate_database        = var.migrate_database
}
