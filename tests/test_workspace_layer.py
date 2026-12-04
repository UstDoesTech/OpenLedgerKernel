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
    assert names == {"state_bucket", "databricks_account_id", "owner_email", "workspace_name"}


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
    assert "vpc_endpoint_ids = terraform_data.endpoints.output" in code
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
    assert passed - {"source"} <= declared
    required = {"name", "region", "account_id", "owner_email", "vpc_endpoint_ids"}
    assert required <= passed
