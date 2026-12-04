"""I-01wi: the workspace-aws layer, checked as text over the OpenTofu, without a cloud account."""
import importlib.util
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / "infra" / "envs" / "uk"
LAYER = ENV / "workspace-aws"
MODULE = ROOT / "infra" / "modules" / "databricks-workspace-aws"

spec = importlib.util.spec_from_file_location("databricks_credential", ROOT / "scripts" / "databricks_credential.py")
credential = importlib.util.module_from_spec(spec)
spec.loader.exec_module(credential)


def hcl(path: Path) -> str:
    return "\n".join(
        "\n".join(l for l in f.read_text().splitlines() if not l.lstrip().startswith("#"))
        for f in sorted(path.glob("*.tf"))
    )


def test_the_layer_has_the_files_every_layer_has():
    for name in ("main.tf", "variables.tf", "outputs.tf", "versions.tf", "disposable.tf", "environment.tf"):
        assert (LAYER / name).is_file(), name
    assert 'backend "s3" {}' in hcl(LAYER)
    assert not list(LAYER.glob("*.tfvars"))


def test_the_name_is_the_one_the_credential_script_serves():
    assert credential.environment(LAYER.name, {"DBX_AWS_HOST": "https://x", "DBX_AWS_CLIENT_ID": "c"}) != {}
    other = [p.name for p in ENV.iterdir() if p.is_dir() and p.name != LAYER.name]
    for name in other:
        if not re.match(r"^workspace-(aws|azure)$", name):
            assert credential.environment(name, {}) == {}, name


def test_there_is_one_account_provider_and_one_call_to_the_aws_workspace_module():
    code = hcl(LAYER)
    assert len(re.findall(r'^provider "databricks"', code, flags=re.M)) == 1
    assert "account_id = var.databricks_account_id" in code
    assert code.count('source = "../../../modules/databricks-workspace-aws"') == 1
    assert len(re.findall(r'^module "workspace"', code, flags=re.M)) == 1


def test_the_layer_reads_the_other_layer_from_state_and_not_from_variables():
    code = hcl(LAYER)
    assert 'key    = "${local.geo}/private-access"' in code
    assert "databricks_endpoint_ids" in code
    assert not re.search(r'variable\s+"[a-z_]*endpoint', code)


def test_no_credential_is_a_variable_or_a_value():
    code = hcl(LAYER)
    for forbidden in ("client_secret", "client_id", "token", "password", "host ="):
        assert forbidden not in code, forbidden
    names = set(re.findall(r'^variable "([a-z_]+)"', code, flags=re.M))
    assert names == {"state_bucket", "databricks_account_id", "owner_email", "workspace_name", "cell_kind", "cell_kinds"}


def test_the_owner_email_has_no_default_and_is_sensitive_and_no_address_is_in_the_layer():
    variables = (LAYER / "variables.tf").read_text()
    block = variables[variables.index('variable "owner_email"') :]
    block = block[: block.index("\n}\n")]
    assert not re.search(r"^\s*default\s*=", block, flags=re.M) and "sensitive   = true" in block
    for f in LAYER.glob("*"):
        assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", f.read_text()), f.name


def test_the_layer_stops_plainly_when_the_endpoints_were_not_made():
    code = hcl(LAYER)
    assert 'resource "terraform_data" "endpoints"' in code and "precondition" in code
    assert "vpc_endpoint_ids = terraform_data.endpoints[0].output" in code
    assert "lifecycle" not in code[code.index('module "workspace"') :], "a module call cannot hold a lifecycle block"


def test_the_flag_comes_only_from_the_lifecycle_file():
    assert "lifecycle.json" in (LAYER / "disposable.tf").read_text()
    assert "disposable       = local.disposable" in hcl(LAYER)
    assert 'variable "disposable"' not in hcl(LAYER)


def test_the_lifecycle_lists_it_after_what_it_reads_and_before_cells():
    layers = json.loads((ENV / "lifecycle.json").read_text())["layers"]
    assert layers.index("private-access") < layers.index("workspace-aws") < layers.index("cells")


def test_it_outputs_what_the_lakebase_cell_checks():
    outputs = hcl(LAYER)
    for name in ("workspace_id", "workspace_url", "private_link", "customer_managed_key"):
        assert f'output "{name}"' in outputs
    assert "kms_key_arn" not in hcl(LAYER).split('output "workspace_id"')[1]


def test_the_module_inputs_it_passes_exist_in_the_module():
    declared = set(re.findall(r'^variable "([a-z_]+)"', hcl(MODULE), flags=re.M))
    code = hcl(LAYER)
    call = code[code.index('module "workspace"') :]
    call = call[: call.index("\n}\n")]
    passed = set(re.findall(r"^\s{2}([a-z_]+)\s*=", call, flags=re.M))
    assert passed - {"source", "count"} <= declared
    required = {"name", "region", "account_id", "owner_email", "vpc_endpoint_ids"}
    assert required <= passed


# ---- I-01wj: the workspace-azure layer ------------------------------------------------------

import ipaddress

AZ_LAYER = ENV / "workspace-azure"
AZ_MODULE = ROOT / "infra" / "modules" / "databricks-workspace-azure"


def test_the_azure_layer_has_the_files_every_layer_has():
    for name in ("main.tf", "variables.tf", "outputs.tf", "versions.tf", "disposable.tf", "environment.tf"):
        assert (AZ_LAYER / name).is_file(), name
    assert 'backend "s3" {}' in hcl(AZ_LAYER)
    assert not list(AZ_LAYER.glob("*.tfvars"))


def test_the_azure_name_is_the_one_the_credential_script_serves():
    assert credential.environment(AZ_LAYER.name, {"DBX_AZURE_HOST": "https://x", "DBX_AZURE_CLIENT_ID": "c"}) != {}
    got = credential.environment(AZ_LAYER.name, {"DBX_AWS_HOST": "https://x", "DBX_AWS_CLIENT_ID": "c"})
    assert not got, "it must not take the AWS credential"


def test_there_is_one_account_provider_and_one_call_to_the_azure_workspace_module():
    code = hcl(AZ_LAYER)
    assert len(re.findall(r'^provider "databricks"', code, flags=re.M)) == 1
    assert "account_id = var.databricks_account_id" in code
    assert code.count('source = "../../../modules/databricks-workspace-azure"') == 1
    assert len(re.findall(r'^module "workspace"', code, flags=re.M)) == 1


def test_the_azure_layer_reads_the_networks_and_private_access_state_and_not_variables():
    code = hcl(AZ_LAYER)
    assert 'key    = "${local.geo}/network"' in code and 'key    = "${local.geo}/private-access"' in code
    assert "outputs.azure_key_vault_id" in code
    names = set(re.findall(r'^variable "([a-z_]+)"', code, flags=re.M))
    assert names == {
        "azure_subscription_id", "state_bucket", "databricks_account_id",
        "databricks_application_object_id", "owner_email", "workspace_name", "workspace_cidr",
        "cell_kind", "cell_kinds",
    }


def test_no_credential_is_a_variable_or_a_value_in_the_azure_layer():
    code = hcl(AZ_LAYER)
    for forbidden in ("client_secret", "client_id", "token", "password", "host ="):
        assert forbidden not in code, forbidden


def test_the_azure_owner_email_has_no_default_and_is_sensitive_and_no_address_is_in_the_layer():
    variables = (AZ_LAYER / "variables.tf").read_text()
    block = variables[variables.index('variable "owner_email"') :]
    block = block[: block.index("\n}\n")]
    assert not re.search(r"^\s*default\s*=", block, flags=re.M) and "sensitive   = true" in block
    for f in AZ_LAYER.glob("*"):
        assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", f.read_text()), f.name


def test_only_the_api_tier_may_reach_the_endpoints():
    assert 'client_cidrs = module.address_plan.azure.subnets["api"]' in hcl(AZ_LAYER)


def test_the_workspace_network_is_a_slash_24_outside_every_range_in_the_address_plan():
    variables = (AZ_LAYER / "variables.tf").read_text()
    cidr = ipaddress.ip_network(re.search(r'default\s*=\s*"(10\.[0-9./]+)"', variables.split('variable "workspace_cidr"')[1]).group(1))
    assert cidr.prefixlen == 24
    plan = json.loads((ROOT / "infra" / "address_plan.json").read_text())
    for geo, clouds in plan["geos"].items():
        for cloud, range_ in clouds.items():
            assert not cidr.overlaps(ipaddress.ip_network(range_)), f"{geo} {cloud}"


def test_the_azure_module_inputs_it_passes_exist_in_the_module():
    declared = set(re.findall(r'^variable "([a-z_]+)"', hcl(AZ_MODULE), flags=re.M))
    code = hcl(AZ_LAYER)
    call = code[code.index('module "workspace"') :]
    call = call[: call.index("\n}\n")]
    passed = set(re.findall(r"^\s{2}([a-z_]+)\s*=", call, flags=re.M))
    assert passed - {"source", "count"} <= declared
    required = {n for n in declared if n != "tags"}
    assert required <= passed, required - passed


def test_the_azure_layer_keeps_the_purge_protected_vault_rules():
    body = hcl(AZ_LAYER)
    for flag in ("purge_soft_delete_on_destroy", "purge_soft_deleted_keys_on_destroy", "purge_soft_deleted_secrets_on_destroy"):
        assert re.search(rf"{flag}\s*=\s*false\b", body), flag
    for flag in ("recover_soft_deleted_key_vaults", "recover_soft_deleted_keys", "recover_soft_deleted_secrets"):
        assert re.search(rf"{flag}\s*=\s*true\b", body), flag


def test_the_azure_layer_comes_after_what_it_reads_and_before_cells():
    layers = json.loads((ENV / "lifecycle.json").read_text())["layers"]
    for read in ("network", "private-access"):
        assert layers.index(read) < layers.index("workspace-azure")
    assert layers.index("workspace-azure") < layers.index("cells")


def test_the_azure_layer_outputs_what_the_lakebase_cell_checks():
    code = hcl(AZ_LAYER)
    for name in ("workspace_id", "workspace_url", "private_link", "customer_managed_key"):
        assert f'output "{name}"' in code


def test_the_azure_layer_uses_the_flag_it_reads_from_the_lifecycle_file():
    assert "lifecycle.json" in (AZ_LAYER / "disposable.tf").read_text()
    assert "local.disposable" in (AZ_LAYER / "main.tf").read_text()
    assert 'variable "disposable"' not in hcl(AZ_LAYER)
