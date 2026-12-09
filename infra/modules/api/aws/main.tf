# One small machine, on Flatcar Container Linux, that runs the API image next to a cell. It has a
# private address and no public one, and a volume encrypted with the tenant's key. Its role may
# read the cell's one API secret, decrypt with the tenant's key and pull the API image, and
# nothing else: not another cell's secrets, and not the database's administrator secret, except for
# the one apply in which a person turns on create_database_role (K-24cc).
module "boot" {
  source = "../../api-boot"

  name           = var.name
  cell           = var.cell
  cloud          = "aws"
  image          = var.image
  secret         = aws_secretsmanager_secret.api.arn
  etcd_endpoints = var.etcd_endpoints
  aws_region     = var.region

  trusted_proxy_cidrs = var.trusted_proxy_cidrs
  migrate_database    = var.migrate_database

  create_database_role = var.create_database_role
  administrator_secret = local.administrator_arn == null ? "" : local.administrator_arn

  # A Lakebase cell's second secret, made by lakebase-access-aws. Its name is known here, so the reference is a
  # name-only ARN and needs no state from a layer that comes later. The read policy takes any suffix.
  databricks_secret = var.lakebase ? "arn:aws:secretsmanager:${split(":", aws_secretsmanager_secret.api.arn)[3]}:${split(":", aws_secretsmanager_secret.api.arn)[4]}:secret:${local.databricks_secret_name}" : ""
}

locals {
  databricks_secret_name = "${var.name}/databricks-client"

  # A Lakebase cell's administrator is a Databricks service principal, and its two files are in a secret of
  # its own, made here only while the one-off role step is on (K-24bo, D-29). Any other cell uses the managed
  # database's own administrator secret, as before.
  lakebase_administrator = var.lakebase && var.create_database_role
  administrator_arn      = local.lakebase_administrator ? aws_secretsmanager_secret.administrator[0].arn : var.administrator_secret_arn
}

# Made empty. A person puts the two files in as the secret's value (admin-oauth.json and admin.conn), from the
# administrator's credentials, which are held in GitHub secrets and are never in OpenTofu's state. With the step
# off there is no such secret.
resource "aws_secretsmanager_secret" "administrator" {
  count                   = local.lakebase_administrator ? 1 : 0
  name                    = "${var.name}/databricks-administrator"
  kms_key_id              = var.kms_key_arn
  recovery_window_in_days = var.disposable ? 0 : 7
  tags                    = var.tags
}

# The secret is made empty. Whoever issues the certificates and tokens puts the values in, so
# they are never in OpenTofu's state.
resource "aws_secretsmanager_secret" "api" {
  name                    = "${var.name}/api"
  kms_key_id              = var.kms_key_arn
  recovery_window_in_days = var.disposable ? 0 : 7
  tags                    = var.tags
}

data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

data "aws_iam_policy_document" "secret" {
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [aws_secretsmanager_secret.api.arn]
  }

  statement {
    actions   = ["kms:Decrypt"]
    resources = [var.kms_key_arn]
  }
}

# The registry: the machine may sign in and read the API image, and nothing else there.
data "aws_iam_policy_document" "registry" {
  statement {
    actions   = ["ecr:GetAuthorizationToken"]
    resources = ["*"]
  }

  statement {
    actions   = ["ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer", "ecr:BatchCheckLayerAvailability"]
    resources = [var.registry_repository_arn]
  }
}

resource "aws_iam_role" "api" {
  name               = var.name
  assume_role_policy = data.aws_iam_policy_document.assume.json
  tags               = var.tags
}

resource "aws_iam_role_policy" "secret" {
  name   = "api-secret"
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.secret.json
}

resource "aws_iam_role_policy" "registry" {
  name   = "api-image"
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.registry.json
}

resource "aws_iam_instance_profile" "api" {
  name = var.name
  role = aws_iam_role.api.name
  tags = var.tags
}

resource "aws_instance" "api" {
  ami                         = var.operating_system_image_id
  instance_type               = var.instance_type
  subnet_id                   = var.subnet_id
  vpc_security_group_ids      = var.security_group_ids
  associate_public_ip_address = false
  iam_instance_profile        = aws_iam_instance_profile.api.name
  user_data                   = module.boot.ignition
  user_data_replace_on_change = false
  tags                        = merge(var.tags, { Name = var.name })

  metadata_options {
    http_endpoint = "enabled"
    http_tokens   = "required"
    # The container runs one network hop further than the machine.
    http_put_response_hop_limit = 2
  }

  root_block_device {
    encrypted  = true
    kms_key_id = var.kms_key_arn
  }

  lifecycle {
    ignore_changes = [ami, user_data]
  }
}

# A managed cell's database: the machine's own role may sign in with a short-lived token (the
# service asks for one each time it connects, K-24a) as one database role on one cluster. The
# grant is made only when the cell is managed, so a self-hosted cell's machine is unchanged.
data "aws_caller_identity" "this" {
  count = var.database_resource_id == null ? 0 : 1
}

data "aws_iam_policy_document" "database" {
  count = var.database_resource_id == null ? 0 : 1

  statement {
    actions   = ["rds-db:connect"]
    resources = ["arn:aws:rds-db:${var.region}:${data.aws_caller_identity.this[0].account_id}:dbuser:${var.database_resource_id}/${var.database_role}"]
  }
}

resource "aws_iam_role_policy" "database" {
  count = var.database_resource_id == null ? 0 : 1

  name   = "api-database"
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.database[0].json
}

# The managed database's administrator secret, readable only while the one-off role step is on. It
# is the one secret named, and the key to decrypt it is the one the role already holds. With the
# step off there is no such policy.
data "aws_iam_policy_document" "administrator" {
  count = var.create_database_role ? 1 : 0

  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = [local.administrator_arn]
  }
}

resource "aws_iam_role_policy" "administrator" {
  count = var.create_database_role ? 1 : 0

  name   = "api-administrator-once"
  role   = aws_iam_role.api.id
  policy = data.aws_iam_policy_document.administrator[0].json
}

# A self-hosted cell's database machines may read and write this one secret, and nothing else
# here (K-19dc). The primary's first start sets the entry `db.conn` in it. A managed cell has no
# such machines, so nothing is made.
data "aws_iam_policy_document" "database_node_secret" {
  statement {
    actions   = ["secretsmanager:GetSecretValue", "secretsmanager:PutSecretValue"]
    resources = [aws_secretsmanager_secret.api.arn]
  }

  statement {
    actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
    resources = [var.kms_key_arn]
  }
}

resource "aws_iam_role_policy" "database_node_secret" {
  for_each = toset(var.node_identities)

  name   = "api-secret-write"
  role   = each.value
  policy = data.aws_iam_policy_document.database_node_secret.json
}
