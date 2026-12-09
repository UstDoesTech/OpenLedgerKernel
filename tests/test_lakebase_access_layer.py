"""I-01wfd: the lakebase-access-aws and lakebase-access-azure layers, checked as text over the OpenTofu."""
import importlib.util
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ENV = ROOT / "infra" / "envs" / "uk"
CLOUDS = ["aws", "azure"]

spec = importlib.util.spec_from_file_location("databricks_credential", ROOT / "scripts" / "databricks_credential.py")
credential = importlib.util.module_from_spec(spec)
spec.loader.exec_module(credential)


def layer(cloud):
    return ENV / f"lakebase-access-{cloud}"


def hcl(path: Path) -> str:
    return "\n".join(
        "\n".join(l for l in f.read_text().splitlines() if not l.lstrip().startswith("#"))
        for f in sorted(path.glob("*.tf"))
    )


def block(code: str, head: str) -> str:
    return code[code.index(head) :].split("\n}\n")[0]


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_layer_has_the_files_every_layer_has(cloud):
    for name in ("main.tf", "variables.tf", "outputs.tf", "versions.tf", "disposable.tf", "environment.tf"):
        assert (layer(cloud) / name).is_file(), name
    assert 'backend "s3" {}' in hcl(layer(cloud))
    assert not list(layer(cloud).glob("*.tfvars"))


@pytest.mark.parametrize("cloud", CLOUDS)
def test_it_reads_the_workspace_lakebase_and_api_layers_of_its_cloud_from_state(cloud):
    code = hcl(layer(cloud))
    for key in (f"workspace-{cloud}", f"lakebase-{cloud}", "api"):
        assert f'key    = "${{local.geo}}/{key}"' in code, key
    other = "azure" if cloud == "aws" else "aws"
    assert f"workspace-{other}" not in code and f"lakebase-{other}" not in code
    assert f'data.terraform_remote_state.api.outputs.machines["{cloud}"]' in code


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_principal_is_made_at_the_account_and_the_permission_in_the_workspace(cloud):
    code = hcl(layer(cloud))
    assert re.search(r'provider "databricks" \{\s*alias\s*=\s*"account"\s*account_id\s*=\s*var\.databricks_account_id\s*\}', code)
    assert re.search(r'provider "databricks" \{\s*alias\s*=\s*"workspace"\s*host\s*=\s*local\.workspace\.workspace_url\s*\}', code)
    principal, access = block(code, 'module "principal"'), block(code, 'module "access"')
    assert f'source = "../../../modules/databricks-principals/{cloud}"' in principal and "databricks = databricks.account" in principal
    assert 'source = "../../../modules/databricks-project-access"' in access and "databricks = databricks.workspace" in access


@pytest.mark.parametrize("cloud", CLOUDS)
def test_it_makes_nothing_for_a_cloud_whose_kind_is_not_lakebase(cloud):
    code = hcl(layer(cloud))
    assert f'enabled = module.kinds.lakebase["{cloud}"]' in code
    assert re.search(r"enabled\s+= local\.enabled", block(code, 'module "principal"'))
    assert re.search(r"enabled\s+= local\.enabled", block(code, 'module "access"'))
    ready = block(code, 'resource "terraform_data" "ready"')
    assert "count = local.enabled ? 1 : 0" in ready and "precondition" in ready
    assert "resource " not in code.replace('resource "terraform_data" "ready"', "")


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_variables_with_no_default_are_the_ones_a_person_must_say(cloud):
    code = hcl(layer(cloud))
    for name in ("state_bucket", "databricks_account_id", "federation_allowed", "project_managers"):
        v = block(code, f'variable "{name}"')
        assert not re.search(r"^\s*default\s*=", v, flags=re.M), name
    assert "sensitive = true" in block(code, 'variable "project_managers"'), "it names people, so it is a secret"
    assert "TF_VAR_project_managers" in block(code, 'variable "project_managers"')
    # Azure's module makes its issuer from the tenant, so only the AWS layer takes one.
    names = ["federation_allowed", "federation_audience"] + (["federation_issuer"] if cloud == "aws" else [])
    for name in names:
        assert "sensitive" not in block(code, f'variable "{name}"'), name
    assert ('variable "federation_issuer"' in code) == (cloud == "aws")
    assert "type        = bool" in block(code, 'variable "federation_allowed"')
    assert "var.project_managers" in block(code, 'module "access"')
    assert "var.federation_allowed" in block(code, 'module "principal"')


@pytest.mark.parametrize("cloud", CLOUDS)
def test_no_credential_is_a_variable_a_value_or_an_output(cloud):
    code = hcl(layer(cloud))
    for name in re.findall(r'^variable "([a-z_]+)"', code, flags=re.M):
        assert not re.search(r"client_secret|oauth|token|password", name), name
    for forbidden in ("client_secret", "DATABRICKS_", "databricks_token", "secret_string"):
        assert forbidden not in code, forbidden
    outputs = re.findall(r'^output "([a-z_]+)"', code, flags=re.M)
    assert outputs == ["kind", "application_id", "federated", "client_store_ref"]


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_name_is_one_the_credential_script_serves_for_its_own_cloud_only(cloud):
    me, other = cloud.upper(), ("AZURE" if cloud == "aws" else "AWS")
    got = credential.environment(layer(cloud).name, {f"DBX_{me}_HOST": "https://h", f"DBX_{me}_CLIENT_ID": "c", f"DBX_{other}_HOST": "https://x", f"DBX_{other}_CLIENT_ID": "x"})
    assert got["DATABRICKS_HOST"] == "https://h" and got["DATABRICKS_CLIENT_ID"] == "c"


def test_the_api_layer_outputs_the_machine_identity_of_each_cell():
    code = hcl(ENV / "api")
    machines = block(code, 'output "machines"')
    assert "module.api_aws.machine_role_arn" in machines and "module.api_aws.machine_role_name" in machines
    for name in ("machine_principal_id", "machine_tenant_id", "secret_role_definition_id"):
        assert f"module.api_azure.{name}" in machines, name
    assert "gcp" not in machines.replace("Google Cloud", "")
    assert not re.search(r"secret_string|password|token", machines.split("value", 1)[1])


def test_the_layers_come_after_api_and_after_their_lakebase_layer():
    layers = json.loads((ENV / "lifecycle.json").read_text())["layers"]
    for cloud in CLOUDS:
        name = f"lakebase-access-{cloud}"
        assert layers.index("api") < layers.index(name)
        assert layers.index(f"lakebase-{cloud}") < layers.index(name)
        assert layers.index(f"workspace-{cloud}") < layers.index(name)
    assert layers.index("lakebase-access-azure") < layers.index("authority")


def test_the_project_managers_are_the_only_new_secret_and_both_layers_name_it():
    env_test = (ROOT / "tests" / "test_envs.py").read_text()
    for cloud in CLOUDS:
        assert f'("lakebase-access-{cloud}", "project_managers")' in env_test
