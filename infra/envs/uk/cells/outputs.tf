locals {
  # One cell per cloud, the same shape whoever runs it, so the layers after this one read it alike. A Lakebase
  # cell is the Lakebase layer's project: it has no nodes and no database resource id, and its secret_ref names
  # the service principal that signs in.
  cell = {
    aws = local.kinds["aws"] == "lakebase" ? {
      kind                 = "lakebase"
      host                 = local.lakebase["aws"].host
      port                 = local.lakebase["aws"].port
      secret_ref           = local.lakebase["aws"].secret_ref
      nodes                = []
      database_resource_id = null
      } : {
      kind                 = one(module.cell_aws[*].kind)
      host                 = one(module.cell_aws[*].host)
      port                 = one(module.cell_aws[*].port)
      secret_ref           = one(module.cell_aws[*].secret_ref)
      nodes                = one(module.cell_aws[*].nodes)
      database_resource_id = one(module.cell_aws[*].database_resource_id)
    }
    azure = local.kinds["azure"] == "lakebase" ? {
      kind                 = "lakebase"
      host                 = local.lakebase["azure"].host
      port                 = local.lakebase["azure"].port
      secret_ref           = local.lakebase["azure"].secret_ref
      nodes                = []
      database_resource_id = null
      } : {
      kind                 = one(module.cell_azure[*].kind)
      host                 = one(module.cell_azure[*].host)
      port                 = one(module.cell_azure[*].port)
      secret_ref           = one(module.cell_azure[*].secret_ref)
      nodes                = one(module.cell_azure[*].nodes)
      database_resource_id = one(module.cell_azure[*].database_resource_id)
    }
    gcp = {
      kind                 = one(module.cell_gcp[*].kind)
      host                 = one(module.cell_gcp[*].host)
      port                 = one(module.cell_gcp[*].port)
      secret_ref           = one(module.cell_gcp[*].secret_ref)
      nodes                = one(module.cell_gcp[*].nodes)
      database_resource_id = one(module.cell_gcp[*].database_resource_id)
    }
  }
}

output "tenant" {
  description = "The tenant these cells belong to."
  value       = local.tenant
}

output "cells" {
  description = "Each cell's kind, private host, port and where its administrator's credential is held, and for a self-hosted cell its nodes and where their certificates go. A Lakebase cell is read from the lakebase layer's state. Never a credential or a certificate."
  value = {
    "aws" = {
      kind       = local.cell.aws.kind
      host       = local.cell.aws.host
      port       = local.cell.aws.port
      secret_ref = local.cell.aws.secret_ref
      nodes      = local.cell.aws.nodes
      # Only a managed cell has one. The API layer names it in the machine's sign-in grant.
      database_resource_id = local.cell.aws.database_resource_id
    }
    "azure" = {
      kind       = local.cell.azure.kind
      host       = local.cell.azure.host
      port       = local.cell.azure.port
      secret_ref = local.cell.azure.secret_ref
      nodes      = local.cell.azure.nodes
      # Only a managed cell has one. The API layer uses it to name the machine's database principal.
      database_resource_id = local.cell.azure.database_resource_id
    }
    "gcp" = {
      kind       = local.cell.gcp.kind
      host       = local.cell.gcp.host
      port       = local.cell.gcp.port
      secret_ref = local.cell.gcp.secret_ref
      nodes      = local.cell.gcp.nodes
      # Only a managed cell has one. The API layer names it in the machine's sign-in grant.
      database_resource_id = local.cell.gcp.database_resource_id
    }
  }
}
