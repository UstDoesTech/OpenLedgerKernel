# A serverless Databricks workspace for a Lakebase cell, in one AWS region, reached only over
# Private Link and encrypted with a customer-managed key (decision D-26, docs/lakebase-fit.md).
#
# A serverless workspace has no cross-account role, no root bucket and no VPC of its own, because
# it has no classic compute plane. Databricks requires a customer-managed VPC only for inbound
# Private Link on a workspace that has one. The endpoints in the API machine's own VPC are made by
# modules/databricks-endpoints-aws, and this module registers them with the Databricks account.
#
# This is account-level. The provider's credential comes from the credentialed workflow (S-08) and is
# never a variable or a value here. The account id is a variable, and the owner's email address
# reaches it as a secret.
locals {
  # The AWS account that Databricks runs the control plane in. It is the one principal the key
  # lets use it (Databricks, "Configure customer-managed keys for encryption").
  databricks_aws_account = "414351767826"
  endpoint_names         = ["databricks_workspace_endpoint", "databricks_performance_endpoint"]
  disposable             = var.disposable
}

data "aws_caller_identity" "current" {}

data "aws_region" "current" {}

check "provider_region" {
  assert {
    condition     = data.aws_region.current.region == var.region
    error_message = "The AWS provider is set to a different region from var.region."
  }
}

# ---- The key ---------------------------------------------------------------------------------

data "aws_iam_policy_document" "key" {
  statement {
    sid       = "ThisAccountManagesTheKey"
    actions   = ["kms:*"]
    resources = ["*"]

    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${data.aws_caller_identity.current.account_id}:root"]
    }
  }

  statement {
    sid       = "DatabricksUsesTheKeyForManagedServices"
    actions   = ["kms:Encrypt", "kms:Decrypt"]
    resources = ["*"]

    principals {
      type        = "AWS"
      identifiers = ["arn:aws:iam::${local.databricks_aws_account}:root"]
    }
  }
}

resource "aws_kms_key" "workspace" {
  description             = "Encrypts the managed services data of the ${var.name} Databricks workspace"
  enable_key_rotation     = true
  deletion_window_in_days = local.disposable ? 7 : 30
  policy                  = data.aws_iam_policy_document.key.json
  tags                    = var.tags
}

resource "aws_kms_alias" "workspace" {
  name          = "alias/${var.name}-databricks-workspace"
  target_key_id = aws_kms_key.workspace.key_id
}

resource "databricks_mws_customer_managed_keys" "workspace" {
  account_id = var.account_id
  use_cases  = ["MANAGED_SERVICES"]

  aws_key_info {
    key_arn   = aws_kms_key.workspace.arn
    key_alias = aws_kms_alias.workspace.name
  }
}

# ---- Private Link ----------------------------------------------------------------------------

resource "databricks_mws_vpc_endpoint" "this" {
  for_each = toset(local.endpoint_names)

  account_id          = var.account_id
  aws_vpc_endpoint_id = var.vpc_endpoint_ids[each.key]
  vpc_endpoint_name   = "${var.name}-${replace(each.key, "_", "-")}"
  region              = var.region
}

resource "databricks_mws_private_access_settings" "this" {
  account_id                   = var.account_id
  private_access_settings_name = "${var.name}-private-access"
  region                       = var.region
  public_access_enabled        = false
  private_access_level         = "ACCOUNT"

  depends_on = [databricks_mws_vpc_endpoint.this]
}

# ---- The workspace ---------------------------------------------------------------------------

resource "databricks_mws_workspaces" "this" {
  account_id                               = var.account_id
  workspace_name                           = var.name
  aws_region                               = var.region
  compute_mode                             = "SERVERLESS"
  pricing_tier                             = "ENTERPRISE"
  private_access_settings_id               = databricks_mws_private_access_settings.this.private_access_settings_id
  managed_services_customer_managed_key_id = databricks_mws_customer_managed_keys.workspace.customer_managed_key_id

  lifecycle {
    precondition {
      condition     = !databricks_mws_private_access_settings.this.public_access_enabled
      error_message = "The workspace is refused: public access is on, so it is not private."
    }
  }
}

# The account owner administers the workspace. The user already exists in the account.
data "databricks_user" "owner" {
  user_name = var.owner_email
}

resource "databricks_mws_permission_assignment" "owner" {
  workspace_id = databricks_mws_workspaces.this.workspace_id
  principal_id = data.databricks_user.owner.id
  permissions  = ["ADMIN"]
}
