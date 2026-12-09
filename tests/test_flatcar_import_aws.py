"""I-01sb: what the AWS import of the pinned Flatcar release needs, and who uses the result.

These read the OpenTofu files as text. They do not run tofu.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRIES = ROOT / "infra" / "envs" / "uk" / "registries"
TF = (REGISTRIES / "flatcar_import.tf").read_text()
LAYERS = ["control-plane", "api", "cells"]


def test_the_bucket_blocks_public_access_every_way_and_the_owner_owns_everything():
    pab = re.search(r'(?ms)^resource "aws_s3_bucket_public_access_block" "flatcar_import" \{.*?^\}', TF).group(0)
    for flag in ("block_public_acls", "block_public_policy", "ignore_public_acls", "restrict_public_buckets"):
        assert re.search(rf"{flag}\s+= true", pab), flag
    assert 'object_ownership = "BucketOwnerEnforced"' in TF


def test_the_bucket_is_encrypted_expires_its_files_and_refuses_plain_http():
    assert 'sse_algorithm = "AES256"' in TF
    assert re.search(r"expiration \{\s+days = 7\s+\}", TF)
    assert "abort_incomplete_multipart_upload" in TF
    assert re.search(r'effect\s+= "Deny"', TF) and 'variable = "aws:SecureTransport"' in TF and 'values   = ["false"]' in TF


def test_the_bucket_name_is_in_the_geo_and_unique_to_the_account_and_nothing_makes_it_public():
    assert 'bucket_name' not in TF
    assert '"ledger-${local.geo}-flatcar-import-${data.aws_caller_identity.current.account_id}"' in TF
    assert "force_destroy = local.disposable" in TF
    for bad in ('acl    =', 'acl =', "public-read", 'Principal": "*"'):
        assert bad not in TF, bad
    # The only statement that names every principal is the one that denies plain http.
    assert TF.count('identifiers = ["*"]') == 1
    assert re.search(r'(?s)effect\s+= "Deny".*?identifiers = \["\*"\]', TF)


def test_the_import_role_is_named_vmimport_trusts_only_the_import_service_and_reads_one_bucket():
    role = re.search(r'(?ms)^resource "aws_iam_role" "vmimport" \{.*?^\}', TF).group(0)
    assert 'name               = "vmimport"' in role
    trust = re.search(r'(?ms)^data "aws_iam_policy_document" "vmimport_trust" \{.*?^\}', TF).group(0)
    assert 'identifiers = ["vmie.amazonaws.com"]' in trust
    assert 'type        = "Service"' in trust
    assert 'variable = "sts:Externalid"' in trust and 'values   = ["vmimport"]' in trust
    policy = re.search(r'(?ms)^data "aws_iam_policy_document" "vmimport" \{.*?^\}', TF).group(0)
    # Reads the one bucket's objects. It may not write to S3, and cannot touch IAM or KMS.
    assert 'actions   = ["s3:GetObject"]' in policy
    assert 'resources = ["${aws_s3_bucket.flatcar_import.arn}/*"]' in policy
    assert not re.search(r"s3:(Put|Delete|\*)", policy)
    for bad in ("iam:", "kms:", "sts:", "ec2:Create", "ec2:Run", "ec2:Delete", "ec2:Terminate"):
        assert bad not in policy, bad
    # `resources = ["*"]` appears once, for the EC2 actions that cannot be limited.
    assert policy.count('resources = ["*"]') == 1
    assert re.search(r'(?s)actions\s+= \["ec2:ModifySnapshotAttribute", "ec2:CopySnapshot", "ec2:RegisterImage", "ec2:Describe\*"\]\s+resources = \["\*"\]', policy)


def test_the_layer_gives_the_bucket_and_region_to_the_workflow_and_prints_no_secret():
    out = (REGISTRIES / "outputs.tf").read_text()
    m = re.search(r'(?ms)^output "flatcar_import" \{.*?^\}', out).group(0)
    assert "bucket = aws_s3_bucket.flatcar_import.bucket" in m and "region = module.regions.aws[0]" in m
    assert "sensitive" not in m


def test_each_aws_layer_uses_the_ami_this_account_imported_and_not_one_from_another_account():
    for layer in LAYERS:
        text = (ROOT / "infra" / "envs" / "uk" / layer / "main.tf").read_text()
        ami = re.search(r'(?ms)^data "aws_ami" "flatcar" \{.*?^\}', text).group(0)
        assert 'owners      = ["self"]' in ami, layer
        assert 'values = ["ledger-flatcar-${local.flatcar.channel}-${local.flatcar.version}"]' in ami, layer


def test_no_file_still_trusts_the_flatcar_projects_account():
    # The frozen copy that tears down the old Europe estate keeps the code as it was, with the public image.
    frozen = (ROOT / "infra" / "envs" / "europe", ROOT / "infra" / "frozen-europe")
    for path in list((ROOT / "infra").rglob("*.tf")) + list((ROOT / ".github").rglob("*.yml")):
        if any(f in path.parents for f in frozen):
            continue
        assert "075585003325" not in path.read_text(), path


def test_the_ami_name_the_workflow_registers_is_the_one_the_layers_look_up():
    wf = (ROOT / ".github" / "workflows" / "publish-images.yml").read_text()
    assert "AMI_NAME=ledger-flatcar-{f['channel']}-{f['version']}" in wf
