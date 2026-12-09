# AWS: what the Flatcar image import needs (I-01sb). The `publish-images` workflow, given the image
# `flatcar-aws`, takes the pinned Flatcar disk file from this repository's release, puts it in the
# bucket below, has EC2 import it as a snapshot and registers an AMI from the snapshot. The AMI and
# the snapshot belong to this account, so machines start from a file checked against a pinned sha256
# and not from an image in someone else's account. Nothing here is a secret.
data "aws_caller_identity" "current" {}

locals {
  # Bucket names are shared by every account, so the account number keeps this one unique.
  flatcar_import_bucket = "ledger-${local.geo}-flatcar-import-${data.aws_caller_identity.current.account_id}"
}

resource "aws_s3_bucket" "flatcar_import" {
  bucket        = local.flatcar_import_bucket
  force_destroy = local.disposable
  tags          = { managed_by = "opentofu", component = "flatcar-import" }
}

resource "aws_s3_bucket_public_access_block" "flatcar_import" {
  bucket                  = aws_s3_bucket.flatcar_import.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_ownership_controls" "flatcar_import" {
  bucket = aws_s3_bucket.flatcar_import.id

  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_server_side_encryption_configuration" "flatcar_import" {
  bucket = aws_s3_bucket.flatcar_import.id

  rule {
    bucket_key_enabled = true

    apply_server_side_encryption_by_default {
      sse_algorithm = "AES256"
    }
  }
}

# The disk files are only needed while EC2 reads them. The snapshot is the copy that is kept.
resource "aws_s3_bucket_lifecycle_configuration" "flatcar_import" {
  bucket = aws_s3_bucket.flatcar_import.id

  rule {
    id     = "expire-import-files"
    status = "Enabled"

    filter {}

    expiration {
      days = 7
    }

    abort_incomplete_multipart_upload {
      days_after_initiation = 1
    }
  }
}

data "aws_iam_policy_document" "flatcar_import_bucket" {
  statement {
    sid       = "OnlyOverTLS"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [aws_s3_bucket.flatcar_import.arn, "${aws_s3_bucket.flatcar_import.arn}/*"]

    principals {
      type        = "*"
      identifiers = ["*"]
    }

    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
}

resource "aws_s3_bucket_policy" "flatcar_import" {
  bucket = aws_s3_bucket.flatcar_import.id
  policy = data.aws_iam_policy_document.flatcar_import_bucket.json

  depends_on = [aws_s3_bucket_public_access_block.flatcar_import]
}

# The service role EC2's VM Import assumes. It must be called vmimport, and it may read this one
# bucket and nothing else in S3. The external id is the one the service sends.
data "aws_iam_policy_document" "vmimport_trust" {
  statement {
    effect  = "Allow"
    actions = ["sts:AssumeRole"]

    principals {
      type        = "Service"
      identifiers = ["vmie.amazonaws.com"]
    }

    condition {
      test     = "StringEquals"
      variable = "sts:Externalid"
      values   = ["vmimport"]
    }
  }
}

resource "aws_iam_role" "vmimport" {
  name               = "vmimport"
  description        = "EC2 VM Import: reads the Flatcar disk file from one bucket"
  assume_role_policy = data.aws_iam_policy_document.vmimport_trust.json
  tags               = { managed_by = "opentofu", component = "flatcar-import" }
}

data "aws_iam_policy_document" "vmimport" {
  statement {
    sid       = "ReadTheImportBucket"
    effect    = "Allow"
    actions   = ["s3:GetBucketLocation", "s3:ListBucket"]
    resources = [aws_s3_bucket.flatcar_import.arn]
  }

  statement {
    sid       = "ReadTheDiskFile"
    effect    = "Allow"
    actions   = ["s3:GetObject"]
    resources = ["${aws_s3_bucket.flatcar_import.arn}/*"]
  }

  # EC2 actions cannot be limited to a resource. The role may not make or change anything else.
  statement {
    sid       = "MakeTheSnapshot"
    effect    = "Allow"
    actions   = ["ec2:ModifySnapshotAttribute", "ec2:CopySnapshot", "ec2:RegisterImage", "ec2:Describe*"]
    resources = ["*"]
  }
}

resource "aws_iam_role_policy" "vmimport" {
  name   = "flatcar-import"
  role   = aws_iam_role.vmimport.id
  policy = data.aws_iam_policy_document.vmimport.json
}
