"""I-01wc: the serverless Databricks workspace on AWS, with Private Link and a customer-managed key.

OpenTofu runs in CI. These read the module as text.
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "infra" / "modules" / "databricks-workspace-aws"
ENDPOINTS = ROOT / "infra" / "modules" / "databricks-endpoints-aws"
DATABRICKS_AWS_ACCOUNT = "414351767826"


def code(path: Path) -> str:
    return "\n".join(l for l in path.read_text().splitlines() if not l.lstrip().startswith("#"))


def src() -> str:
    return "\n".join(code(p) for p in sorted(MODULE.glob("*.tf")))


def block(text: str, header: str) -> str:
    start = text.index(header)
    depth, i = 0, text.index("{", start)
    begin = i
    while True:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
        if depth == 0:
            return text[begin:i]


# ---- the shape ----------------------------------------------------------------------------


def test_the_workspace_is_serverless_with_no_role_bucket_or_vpc_of_its_own():
    text = src()
    workspace = block(text, 'resource "databricks_mws_workspaces" "this"')
    assert 'compute_mode                             = "SERVERLESS"' in workspace
    for absent in ("credentials_id", "storage_configuration_id", "network_id"):
        assert absent not in workspace, absent
    for absent in ("aws_iam_role", "aws_s3_bucket", "aws_vpc\"", "databricks_mws_credentials", "databricks_mws_storage_configurations", "databricks_mws_networks"):
        assert absent not in text, absent


def test_the_workspace_has_a_private_access_setting_with_public_access_off_and_the_key_configuration():
    text = src()
    workspace = block(text, 'resource "databricks_mws_workspaces" "this"')
    assert "private_access_settings_id" in workspace and "managed_services_customer_managed_key_id" in workspace
    pas = block(text, 'resource "databricks_mws_private_access_settings" "this"')
    assert "public_access_enabled        = false" in pas
    assert 'region                       = var.region' in pas
    assert 'aws_region                               = var.region' in workspace


def test_both_endpoints_are_registered_with_the_account_in_the_workspaces_region():
    text = src()
    assert 'endpoint_names         = ["databricks_workspace_endpoint", "databricks_performance_endpoint"]' in text
    reg = block(text, 'resource "databricks_mws_vpc_endpoint" "this"')
    assert "for_each = toset(local.endpoint_names)" in reg and "region              = var.region" in reg
    # The names are the ones modules/databricks-endpoints-aws gives its endpoints.
    flows = json.loads((ROOT / "infra" / "flows.json").read_text())["endpoint_flows"]
    assert {f["destination"] for f in flows} == {"databricks_workspace_endpoint", "databricks_performance_endpoint"}


def test_the_private_access_setting_waits_for_the_registrations():
    pas = block(src(), 'resource "databricks_mws_private_access_settings" "this"')
    assert "depends_on = [databricks_mws_vpc_endpoint.this]" in pas


# ---- refused without Private Link or the key ---------------------------------------------


def test_the_workspace_is_refused_without_both_endpoints_and_with_public_access_on():
    variables = code(MODULE / "variables.tf")
    endpoints = block(variables, 'variable "vpc_endpoint_ids"')
    assert "databricks_workspace_endpoint" in endpoints and "databricks_performance_endpoint" in endpoints
    assert "validation" in endpoints and "no default" not in endpoints
    assert not re.search(r"^\s*default\s*=", endpoints, re.M), "the endpoints are always given"
    workspace = block(src(), 'resource "databricks_mws_workspaces" "this"')
    assert "precondition" in workspace and "!databricks_mws_private_access_settings.this.public_access_enabled" in workspace


def test_the_key_is_not_optional():
    text = src()
    workspace = block(text, 'resource "databricks_mws_workspaces" "this"')
    assert "databricks_mws_customer_managed_keys.workspace.customer_managed_key_id" in workspace
    for header in ('resource "databricks_mws_customer_managed_keys" "workspace"', 'resource "aws_kms_key" "workspace"'):
        assert not re.search(r"^\s*(count|for_each)\s*=", block(text, header), re.M), header


def test_the_outputs_say_that_private_link_and_the_key_are_set():
    out = code(MODULE / "outputs.tf")
    pl = block(out, 'output "private_link"')
    assert "private_access_settings_id != null" in pl and "!databricks_mws_private_access_settings.this.public_access_enabled" in pl
    key = block(out, 'output "customer_managed_key"')
    assert "managed_services_customer_managed_key_id != null" in key
    for name in ("workspace_id", "workspace_url", "kms_key_arn"):
        assert f'output "{name}"' in out


# ---- the key's policy ----------------------------------------------------------------------


def statements():
    policy = block(src(), 'data "aws_iam_policy_document" "key"')
    return re.findall(r"statement \{(.*?)\n  \}", policy, re.S)


def test_the_key_policy_has_two_statements_and_no_other_principal():
    found = statements()
    assert len(found) == 2
    principals = re.findall(r'identifiers = \["([^"]+)"\]', "\n".join(found))
    assert principals == [
        "arn:aws:iam::${data.aws_caller_identity.current.account_id}:root",
        "arn:aws:iam::${local.databricks_aws_account}:root",
    ]
    assert f'databricks_aws_account = "{DATABRICKS_AWS_ACCOUNT}"' in src()
    assert '"*"' not in re.sub(r'resources\s*=\s*\["\*"\]', "", "\n".join(found)), "no wildcard principal"


def test_databricks_may_only_encrypt_and_decrypt_and_this_account_manages_the_key():
    this, databricks = statements()
    assert 'actions   = ["kms:*"]' in this
    assert 'actions   = ["kms:Encrypt", "kms:Decrypt"]' in databricks
    assert "Allow" not in databricks and "effect" not in databricks  # the default is Allow, stated nowhere else


def test_the_key_rotates_and_is_deleted_late_unless_the_environment_is_disposable():
    key = block(src(), 'resource "aws_kms_key" "workspace"')
    assert "enable_key_rotation     = true" in key
    assert "deletion_window_in_days = local.disposable ? 7 : 30" in key
    variable = block(code(MODULE / "variables.tf"), 'variable "disposable"')
    assert "default     = false" in variable


# ---- credentials and the owner's address --------------------------------------------------


def test_no_databricks_credential_is_a_variable_or_a_value():
    text = "\n".join(code(p) for p in sorted(MODULE.glob("*.tf")))
    assert not re.search(r"client_secret|\btoken\b|\bpassword\b|azure_client|\bdapi[0-9a-f]{8,}", text, re.I)
    assert "DATABRICKS_" not in text
    assert not re.search(r'^provider\s+"', text, re.M) and not re.search(r"^\s*host\s*=", text, re.M), "the module configures no provider; the workflow does"


def test_the_account_id_is_a_variable_with_no_default():
    variable = block(code(MODULE / "variables.tf"), 'variable "account_id"')
    assert not re.search(r"^\s*default\s*=", variable, re.M)


def test_the_owner_email_is_a_sensitive_variable_with_no_default_and_no_address_is_in_the_module():
    variable = block(code(MODULE / "variables.tf"), 'variable "owner_email"')
    assert "sensitive   = true" in variable and not re.search(r"^\s*default\s*=", variable, re.M)
    assert not re.search(r"[A-Za-z0-9._%+-]+@(?!\[)[A-Za-z0-9.-]+\.[a-z]{2,}", "\n".join(f.read_text() for f in MODULE.glob("*")))


def test_the_owner_is_made_an_administrator_of_this_workspace_only():
    text = src()
    assignment = block(text, 'resource "databricks_mws_permission_assignment" "owner"')
    assert 'permissions  = ["ADMIN"]' in assignment
    assert "databricks_mws_workspaces.this.workspace_id" in assignment
    assert "var.owner_email" in block(text, 'data "databricks_user" "owner"')


def test_the_layer_that_applies_it_is_not_in_this_task():
    assert not (ROOT / "infra" / "envs" / "uk" / "workspace-aws").exists()


def test_every_account_level_resource_is_given_the_account_id():
    text = src()
    for kind in ("databricks_mws_customer_managed_keys", "databricks_mws_vpc_endpoint", "databricks_mws_private_access_settings", "databricks_mws_workspaces"):
        body = block(text, f'resource "{kind}"')
        assert re.search(r"account_id\s*=\s*var\.account_id", body), kind
