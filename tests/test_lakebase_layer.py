"""I-01wfb: the lakebase-aws and lakebase-azure layers, checked as text over the OpenTofu, without a cloud account."""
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
    return ENV / f"lakebase-{cloud}"


def hcl(path: Path) -> str:
    return "\n".join(
        "\n".join(l for l in f.read_text().splitlines() if not l.lstrip().startswith("#"))
        for f in sorted(path.glob("*.tf"))
    )


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_layer_has_the_files_every_layer_has(cloud):
    for name in ("main.tf", "variables.tf", "outputs.tf", "versions.tf", "disposable.tf", "environment.tf"):
        assert (layer(cloud) / name).is_file(), name
    assert 'backend "s3" {}' in hcl(layer(cloud))
    assert not list(layer(cloud).glob("*.tfvars"))


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_name_is_one_the_credential_script_serves_for_its_own_cloud_only(cloud):
    me, other = cloud.upper(), ("AZURE" if cloud == "aws" else "AWS")
    got = credential.environment(layer(cloud).name, {f"DBX_{me}_HOST": "https://h", f"DBX_{me}_CLIENT_ID": "c", f"DBX_{other}_HOST": "https://x", f"DBX_{other}_CLIENT_ID": "x"})
    assert got and got["DATABRICKS_HOST"] == "https://h" and got["DATABRICKS_CLIENT_ID"] == "c"


@pytest.mark.parametrize("cloud", CLOUDS)
def test_it_reads_the_workspace_and_cell_first_layers_from_state_and_points_the_provider_at_the_workspace(cloud):
    code = hcl(layer(cloud))
    assert f'key    = "${{local.geo}}/workspace-{cloud}"' in code and 'key    = "${local.geo}/cell-first"' in code
    assert re.search(r'provider "databricks" \{\s*host = local\.workspace\.workspace_url\s*\}', code)
    assert "account_id" not in code, "this layer works inside the workspace, not the account console"


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_project_is_made_through_modules_postgres_as_a_lakebase_cell_and_only_for_a_lakebase_cloud(cloud):
    code = hcl(layer(cloud))
    call = code[code.index('module "cell"') :].split("\n}\n")[0]
    assert 'source = "../../../modules/postgres"' in call and 'provider_kind       = "lakebase"' in call
    assert f'cloud               = "{cloud}"' in call and "count  = local.enabled ? 1 : 0" in call
    assert f'enabled = module.kinds.lakebase["{cloud}"]' in code
    assert code.count('module "cell"') == 1
    for resource in ('resource "terraform_data" "workspace"', 'data "databricks_current_user" "administrator"'):
        assert "count" in code[code.index(resource) :].split("\n}\n")[0], resource


@pytest.mark.parametrize("cloud", CLOUDS)
def test_it_passes_the_workspaces_private_link_and_key_statements_and_the_module_refuses_without_them(cloud):
    code = hcl(layer(cloud))
    assert "databricks = local.project" in code
    assert "private_link                 = local.workspace.private_link" in code
    assert "customer_managed_key         = local.workspace.customer_managed_key" in code
    facade = (ROOT / "infra" / "modules" / "postgres" / "main.tf").read_text()
    assert "try(var.databricks.private_link, false) && try(var.databricks.customer_managed_key, false)" in facade
    assert 'local.kind != "lakebase" ||' in facade


@pytest.mark.parametrize("cloud", CLOUDS)
def test_it_stops_plainly_when_the_workspace_layer_made_no_workspace(cloud):
    block = hcl(layer(cloud))
    block = block[block.index('resource "terraform_data" "workspace"') :].split("\n}\n")[0]
    assert "precondition" in block and f"workspace-{cloud}" in block and "workspace_url != null" in block


@pytest.mark.parametrize("cloud", CLOUDS)
def test_it_outputs_the_host_the_port_and_the_project_id_and_never_a_credential(cloud):
    code = hcl(layer(cloud))
    outputs = re.findall(r'^output "([a-z_]+)"', code, flags=re.M)
    assert outputs == ["kind", "host", "port", "secret_ref", "project_id", "private_link", "customer_managed_key"]
    values = "\n".join(re.findall(r"^\s*value\s*=.*$", code, flags=re.M))
    for forbidden in ("token", "password", "client_id"):
        assert forbidden not in values.lower(), forbidden
    assert values.lower().count("secret") == 1 and "module.cell[*].secret_ref" in values, "only the reference, which names a principal and is no credential"
    for forbidden in ("client_secret", "DATABRICKS_", "databricks_token", "databricks_service_principal"):
        assert forbidden not in code, forbidden


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_variables_are_names_and_switches_and_no_secret(cloud):
    code = hcl(layer(cloud))
    assert set(re.findall(r'^variable "([a-z_]+)"', code, flags=re.M)) == {"state_bucket", "cell_kind", "cell_kinds", "deletion_protection"}
    assert 'variable "disposable"' not in code and "lifecycle.json" in (layer(cloud) / "disposable.tf").read_text()
    assert "disposable          = local.disposable" in code


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_project_name_starts_with_a_letter_and_is_made_of_allowed_characters(cloud):
    code = hcl(layer(cloud))
    assert re.search(r'name   = "\$\{local\.env_name\}-\$\{trimprefix\(local\.tenant, "ten_"\)\}-' + cloud + '-001"', code)
    env = (layer(cloud) / "environment.tf").read_text()
    assert "env_name = basename(dirname(abspath(path.module)))" in env
    assert re.fullmatch(r"[a-z][a-z0-9-]*", ENV.name), "the environment's directory name starts the project's name"


def test_the_layers_come_after_their_workspace_layer_and_before_cells():
    layers = json.loads((ENV / "lifecycle.json").read_text())["layers"]
    for cloud in CLOUDS:
        assert layers.index(f"workspace-{cloud}") < layers.index(f"lakebase-{cloud}") < layers.index("cells")
        assert layers.index("cell-first") < layers.index(f"lakebase-{cloud}")


def test_the_credential_script_serves_exactly_the_six_names_and_no_other_lakebase_name():
    names = [f"{p}-{c}" for p in ("workspace", "lakebase", "lakebase-access") for c in CLOUDS]
    for name in names:
        assert credential.environment(name, {"DBX_AWS_HOST": "https://h", "DBX_AWS_CLIENT_ID": "c", "DBX_AZURE_HOST": "https://h", "DBX_AZURE_CLIENT_ID": "c"})
    for name in ("lakebase", "lakebase-gcp", "lakebase-access", "lakebase-aws2", "lakebase-access-aws-1", "databricks-aws"):
        assert credential.environment(name, {"DBX_AWS_HOST": "https://h", "DBX_AWS_CLIENT_ID": "c"}) == {}, name


def test_no_other_layer_name_could_be_given_the_credential():
    for p in ENV.iterdir():
        if p.is_dir() and not re.fullmatch(r"(workspace|lakebase|lakebase-access)-(aws|azure)", p.name):
            assert credential.environment(p.name, {"DBX_AWS_HOST": "https://h", "DBX_AWS_CLIENT_ID": "c"}) == {}, p.name
