"""I-01we: the Databricks identity of a Lakebase cell's API machine, checked as text over the OpenTofu.

Nothing is applied. The modules are infra/modules/databricks-principals/{aws,azure}.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MODULES = ROOT / "infra" / "modules"
PRINCIPALS = MODULES / "databricks-principals"
ACCESS = MODULES / "databricks-project-access"
CLOUDS = ["aws", "azure"]


def hcl(path: Path) -> str:
    return "\n".join(
        "\n".join(l for l in f.read_text().splitlines() if not l.lstrip().startswith("#"))
        for f in sorted(path.glob("*.tf"))
    )


def blocks(code: str, kind: str):
    """Yield (labels, body) for each top-level block of a kind, by brace matching."""
    for m in re.finditer(rf'^{kind}\s+((?:"[^"]*"\s*)+)\{{', code, flags=re.M):
        depth, i = 1, m.end()
        while depth and i < len(code):
            depth += {"{": 1, "}": -1}.get(code[i], 0)
            i += 1
        yield re.findall(r'"([^"]*)"', m.group(1)), code[m.end() : i - 1]


def resources(cloud: str) -> dict:
    return {tuple(labels): body for labels, body in blocks(hcl(PRINCIPALS / cloud), "resource")}


def one(cloud: str, kind: str, name: str) -> str:
    return resources(cloud)[(kind, name)]


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_module_exists_with_the_usual_files_and_no_provider_alias(cloud):
    for f in ("main.tf", "variables.tf", "outputs.tf", "versions.tf"):
        assert (PRINCIPALS / cloud / f).is_file(), f
    # `tofu validate` runs on each module alone, which a configuration alias would fail; the layer
    # chooses the account or the workspace provider when it calls the module.
    files = list(PRINCIPALS.rglob("*.tf")) + list(ACCESS.glob("*.tf"))
    assert files and "configuration_aliases" not in "".join(f.read_text() for f in files)


def test_the_project_access_module_exists_with_the_usual_files():
    for f in ("main.tf", "variables.tf", "versions.tf"):
        assert (ACCESS / f).is_file(), f


@pytest.mark.parametrize("cloud", CLOUDS)
def test_a_cell_that_is_not_lakebase_makes_none_of_it(cloud):
    code = hcl(PRINCIPALS / cloud)
    variables = hcl(PRINCIPALS / cloud)
    block = next(b for l, b in blocks(variables, "variable") if l == ["enabled"])
    assert "default" not in block, "enabled has no default: the caller must say"
    assert re.search(r"^\s*on\s*=\s*var\.enabled \? 1 : 0$", code, flags=re.M)
    assert re.search(r"^\s*federated\s*=\s*var\.enabled && var\.federation_allowed$", code, flags=re.M)
    assert re.search(r"^\s*secret\s*=\s*var\.enabled && !var\.federation_allowed$", code, flags=re.M)
    for (kind, name), body in resources(cloud).items():
        assert re.search(r"^\s*count\s*=\s*(local\.on|local\.federated \? 1 : 0|local\.secret \? 1 : 0)\s*$", body, flags=re.M), f"{kind}.{name} would exist for a cell that is not Lakebase"
    for labels, body in blocks(code, "data"):
        assert "count = local.secret ? 1 : 0" in body, labels


def test_a_cell_that_is_not_lakebase_gets_no_project_permission():
    code = hcl(ACCESS)
    block = next(b for l, b in blocks(code, "variable") if l == ["enabled"])
    assert "default" not in block
    assert re.search(r"^\s*on\s*=\s*var\.enabled \? 1 : 0$", code, flags=re.M)
    bodies = [b for l, b in blocks(code, "resource")]
    assert bodies and all(re.search(r"^\s*count\s*=\s*local\.on\s*$", b, flags=re.M) for b in bodies)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_one_service_principal_that_is_a_plain_user_and_never_an_administrator(cloud):
    code = hcl(PRINCIPALS / cloud)
    assert len(re.findall(r'^resource "databricks_service_principal" ', code, flags=re.M)) == 1
    assignment = one(cloud, "databricks_mws_permission_assignment", "cell")
    assert 'permissions  = ["USER"]' in assignment
    assert "var.workspace_id" in assignment
    assert "databricks_group_member" not in code and "databricks_group " not in code
    assert not re.search(r"account_admin|workspace_admin|admins|ADMIN\b", code.replace("CAN_MANAGE", "")), "no administrator role"
    assert "databricks_entitlements" not in code and "databricks_user_role" not in code


@pytest.mark.parametrize("cloud", CLOUDS)
def test_permission_is_on_this_cells_project_only(cloud):
    code = hcl(ACCESS)
    permissions = [b for l, b in blocks(code, "resource") if "database_project_name" in b]
    assert len(permissions) == 1
    assert re.search(r"database_project_name\s*=\s*var\.project_id\b", permissions[0])
    assert permissions[0].count("CAN_USE") == 1
    assert "for_each" not in permissions[0].split("dynamic")[0]
    names = set(re.findall(r'^variable "([a-z_]+)"', code, flags=re.M))
    assert "project_ids" not in names and "projects" not in names
    variable = next(b for l, b in blocks(code, "variable") if l == ["project_id"])
    assert "type        = string" in variable


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_project_managers_are_kept_because_the_permission_replaces_the_list(cloud):
    code = hcl(ACCESS)
    assert 'dynamic "access_control"' in code and "var.project_managers" in code
    variable = next(b for l, b in blocks(code, "variable") if l == ["project_managers"])
    assert "length(var.project_managers) > 0" in variable
    assert 'permission_level       = "CAN_MANAGE"' in code


def test_the_aws_federation_policy_trusts_the_machines_role_and_nothing_else():
    policy = one("aws", "databricks_service_principal_federation_policy", "machine")
    assert re.search(r"count\s*=\s*local\.federated \? 1 : 0", policy)
    assert "subject   = var.machine_role_arn" in policy
    assert "issuer    = var.federation_issuer" in policy and "audiences = [var.federation_audience]" in policy
    assert "*" not in re.sub(r"description.*", "", policy)
    assert len(re.findall(r'^resource "databricks_service_principal_federation_policy" ', hcl(PRINCIPALS / "aws"), flags=re.M)) == 1
    assert 'startswith(var.federation_issuer, "https://")' in policy


def test_the_azure_federation_policy_trusts_the_machines_identity_and_nothing_else():
    policy = one("azure", "databricks_service_principal_federation_policy", "machine")
    assert "subject   = var.machine_principal_id" in policy
    assert 'issuer    = "https://login.microsoftonline.com/${var.tenant_id}/v2.0"' in policy
    assert "*" not in re.sub(r"description.*", "", policy)
    assert len(re.findall(r'^resource "databricks_service_principal_federation_policy" ', hcl(PRINCIPALS / "azure"), flags=re.M)) == 1














@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_outputs_are_identifiers_only(cloud):
    outputs = hcl(PRINCIPALS / cloud)
    names = [l[0] for l, _ in blocks(outputs, "output")]
    assert names == ["application_id", "service_principal_id", "federated", "client_store_ref"]


def test_the_aws_api_module_gives_its_role_for_the_policy_to_trust():
    outputs = hcl(MODULES / "api" / "aws")
    assert re.search(r'output "machine_role_arn"[^}]*aws_iam_role\.api\.arn', outputs)
    assert re.search(r'output "machine_role_name"[^}]*aws_iam_role\.api\.name', outputs)


def test_the_azure_api_module_gives_its_identity_and_its_secret_role():
    outputs = hcl(MODULES / "api" / "azure")
    assert re.search(r'output "machine_principal_id"[^}]*identity\[0\]\.principal_id', outputs)
    assert re.search(r'output "machine_tenant_id"[^}]*identity\[0\]\.tenant_id', outputs)
    assert re.search(r'output "secret_role_definition_id"[^}]*azurerm_role_definition\.secret', outputs)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_every_variable_is_described_and_a_default_never_holds_a_credential(cloud):
    for labels, body in blocks(hcl(PRINCIPALS / cloud), "variable"):
        assert "description" in body, labels
        default = re.search(r"default\s*=\s*(.*)", body)
        if default:
            assert not re.search(r"secret|token|password|AKIA", default.group(1), re.I), labels


@pytest.mark.parametrize("cloud", CLOUDS)
def test_no_client_secret_is_made_when_federation_is_allowed(cloud):
    secret = one(cloud, "databricks_service_principal_secret", "fallback")
    assert re.search(r"count\s*=\s*local\.secret \? 1 : 0", secret)
    code = hcl(PRINCIPALS / cloud)
    assert len(re.findall(r'^resource "databricks_service_principal_secret" ', code, flags=re.M)) == 1
    variable = next(b for l, b in blocks(code, "variable") if l == ["federation_allowed"])
    assert "default" not in variable, "the caller must say whether federation is allowed"


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_fallback_secret_is_never_an_output_or_a_variable_and_has_one_use(cloud):
    """Decision D-28: the one exception to 'no secret in state'. It goes to one place and nowhere else."""
    code = hcl(PRINCIPALS / cloud)
    outputs = "\n".join(re.findall(r"^\s*value\s*=.*$", code.split('output "application_id"')[1], flags=re.M))
    assert "fallback" not in outputs and "client_secret" not in outputs and ".secret" not in outputs
    assert len(re.findall(r"databricks_service_principal_secret\.fallback\[0\]\.secret", code)) == 1, "its one use is the store"
    variables = {l[0] for l, _ in blocks(code, "variable")}
    assert not any(re.search(r"secret|token|password", v) for v in variables - {"machine_secret_role_definition_id", "secret_name"})
    assert not list((PRINCIPALS / cloud).glob("*.tfvars"))
    for forbidden in ("random_password", "databricks_token", "local_file", "output_file", "null_resource", "local-exec"):
        assert forbidden not in code, forbidden


def test_the_only_secret_in_state_is_the_one_client_secret_per_module():
    """No other module may make a secret value. Only the principals modules name a Databricks client secret."""
    for tf in (ROOT / "infra").rglob("*.tf"):
        if ".terraform" in tf.parts or PRINCIPALS in tf.parents:
            continue
        assert "databricks_service_principal_secret" not in tf.read_text(), tf


def test_the_aws_machine_may_read_the_fallback_secret_and_nothing_more():
    policy = next(b for l, b in blocks(hcl(PRINCIPALS / "aws"), "data") if l == ["aws_iam_policy_document", "client"])
    assert 'actions   = ["secretsmanager:GetSecretValue"]' in policy
    # The machine reads the secret by name, so the policy takes the secret's own ARN with any suffix (K-24bd).
    assert 'resources = [replace(aws_secretsmanager_secret.client[0].arn, "/-[A-Za-z0-9]{6}$/", "-??????")]' in policy
    assert "role   = var.machine_role_name" in one("aws", "aws_iam_role_policy", "client")
    assert "kms_key_id              = var.kms_key_arn" in one("aws", "aws_secretsmanager_secret", "client")


def test_the_azure_machine_may_read_the_fallback_secret_and_nothing_more():
    assignment = one("azure", "azurerm_role_assignment", "client")
    assert "scope              = azurerm_key_vault_secret.client[0].resource_versionless_id" in assignment
    assert "role_definition_id = var.machine_secret_role_definition_id" in assignment
    assert "principal_id       = var.machine_principal_id" in assignment


def test_the_decision_that_allows_it_is_recorded_as_decided():
    import yaml

    doc = yaml.safe_load((ROOT / "plan" / "tasks.yaml").read_text())
    d28 = next(d for d in doc["decisions"] if d["id"] == "D-28")
    assert d28["status"] == "decided" and "state exception" in d28["outcome"]


@pytest.mark.parametrize("cloud", CLOUDS)
def test_federation_needs_an_issuer_and_an_audience(cloud):
    policy = one(cloud, "databricks_service_principal_federation_policy", "machine")
    assert "precondition" in policy and 'federation_audience != ""' in policy
