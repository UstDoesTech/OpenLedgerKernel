"""K-19dc: a self-hosted cell's database machines may read and write that cell's own API secret.

The secret is made by the api layer, after the cells layer, so the node's configuration names it
by a rule both layers build the same way, and the api layer grants the machines their right.
HCL cannot be run here, so these tests read the files and check the rule, the grants and that a
managed cell is given none.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
PG = ROOT / "infra" / "modules" / "postgres"
API = ROOT / "infra" / "modules" / "api"
LAYER = ROOT / "infra" / "envs" / "uk" / "api" / "main.tf"
CELLS = ROOT / "infra" / "envs" / "uk" / "cells" / "cells.tf"

CLOUDS = {"aws": "aws", "azure": "azure", "gcp": "gcp"}


def code(path):
    return "\n".join(l for l in path.read_text().splitlines() if not l.strip().startswith("#"))


def api_secret_local(cloud):
    text = code(PG / f"{cloud}-self-hosted" / "main.tf")
    return re.search(r"\n  api_secret = (.+)\n", text).group(1)


def test_only_the_primary_is_told_where_the_api_secret_is_and_how_the_api_reaches_it():
    for cloud in CLOUDS:
        text = code(PG / f"{cloud}-self-hosted" / "main.tf")
        assert "jsonencode(merge({" in text
        assert "  api_fields = { api_secret = local.api_secret, api_host = local.addresses[0] }" in text
        assert "  }, i == 0 ? local.api_fields : {}))]" in text, cloud


def test_each_cloud_builds_the_secret_name_as_its_api_module_does():
    # The api module is given `<cell>-api` as its name and names the secret from that.
    cell = "cell-001"
    api_name = f"{cell}-api"
    aws_api = re.search(r'resource "aws_secretsmanager_secret" "api" \{\s*name\s*= "([^"]+)"', code(API / "aws" / "main.tf")).group(1)
    azure_api = re.search(r'resource "azurerm_key_vault_secret" "api" \{\s*name\s*= "([^"]+)"', code(API / "azure" / "main.tf")).group(1)
    gcp_api = re.search(r'resource "google_secret_manager_secret" "api" \{\s*secret_id = "([^"]+)"', code(API / "gcp" / "main.tf")).group(1)
    made = {
        "aws": aws_api.replace("${var.name}", api_name),
        "azure": azure_api.replace("${var.name}", api_name),
        "gcp": gcp_api.replace("${var.name}", api_name),
    }
    assert made == {"aws": "cell-001-api/api", "azure": "cell-001-api-api", "gcp": "cell-001-api-api"}
    # The node's reference ends with the same name, built from the cell's own name.
    ends = {
        "aws": re.search(r":secret:(\$\{var\.name\}-api/api)\"$", api_secret_local("aws")).group(1),
        "azure": re.search(r"/secrets/(\$\{var\.name\}-api-api)\"$", api_secret_local("azure")).group(1),
        "gcp": re.search(r"/secrets/(\$\{var\.name\}-api-api)\"$", api_secret_local("gcp")).group(1),
    }
    for cloud, template in ends.items():
        assert template.replace("${var.name}", cell) == made[cloud], cloud


def test_the_reference_is_in_the_cells_own_account_vault_and_project():
    # Each is taken from the cell's administrator secret, which the same module makes in the same place.
    aws = api_secret_local("aws")
    assert 'split(":", aws_secretsmanager_secret.administrator.arn)[4]' in aws and "${var.region}" in aws
    assert 'regex("^(https://[^/]+)/", local.secret_id)[0]' in api_secret_local("azure")
    assert 'split("/", google_secret_manager_secret.administrator.id)[1]' in api_secret_local("gcp")


def test_the_cell_names_in_both_layers_are_the_same():
    layer = code(LAYER)
    cells = code(CELLS)
    for cloud in CLOUDS:
        assert re.search(rf'{cloud}\s*=\s*"\$\{{local\.slug\}}-{cloud}-001"', layer), cloud
        assert re.search(rf'name\s*=\s*"\$\{{local\.slug\}}-{cloud}-001"', cells), cloud
        assert re.search(rf'name\s*=\s*"\$\{{local\.names\.{cloud}\}}-api"', layer), cloud


def test_the_node_outputs_name_the_identity_the_api_layer_grants():
    expect = {
        "aws": "aws_iam_role.node[i].name",
        "azure": "azurerm_linux_virtual_machine.node[i].identity[0].principal_id",
        "gcp": "google_service_account.node[i].email",
    }
    for cloud, value in expect.items():
        out = code(PG / f"{cloud}-self-hosted" / "outputs.tf")
        assert re.search(rf"identity\s*= {re.escape(value)}", out), cloud


def test_the_api_layer_gives_each_cloud_only_its_own_cells_nodes_and_none_for_a_managed_cell():
    layer = code(LAYER)
    assert 'node_identities = { for cloud in ["aws", "azure", "gcp"] : cloud => [for n in try(local.cells[cloud].nodes, []) : n.identity] }' in layer
    for cloud in CLOUDS:
        block = re.search(rf'module "api_{cloud}" \{{(.*?)\n\}}', layer, re.S).group(1)
        assert re.search(rf'node_identities\s*= local\.node_identities\["{cloud}"\]', block), cloud
    # Only a self-hosted cell has nodes. The cells layer says [] for every other kind.
    outputs = code(ROOT / "infra" / "envs" / "uk" / "cells" / "outputs.tf")
    assert outputs.count("nodes                = []") == 2  # Lakebase, in two clouds
    for cloud in CLOUDS:
        assert f"module.cell_{cloud}[*].nodes" in outputs


def test_a_module_gives_the_right_only_through_the_list_which_is_empty_by_default():
    for cloud in CLOUDS:
        variables = code(API / cloud / "variables.tf")
        block = re.search(r'variable "node_identities" \{(.*?)\n\}', variables, re.S).group(1)
        assert "type        = list(string)" in block and "default     = []" in block
        main = code(API / cloud / "main.tf")
        assert main.count("var.node_identities") == (2 if cloud == "gcp" else 1)
    # The managed forms of the cell's database have no such thing.
    for form in ("aws-managed", "azure-managed", "gcp-managed", "lakebase"):
        for f in (PG / form).glob("*.tf"):
            assert "node_identities" not in f.read_text(), f


def test_the_right_is_on_the_one_secret_and_never_widened():
    aws = code(API / "aws" / "main.tf")
    doc = re.search(r'data "aws_iam_policy_document" "database_node_secret" \{(.*?)\n\}\n', aws, re.S).group(1)
    assert doc.count("resources") == 2 and '"*"' not in doc
    assert 'actions   = ["secretsmanager:GetSecretValue", "secretsmanager:PutSecretValue"]' in doc
    assert 'resources = [aws_secretsmanager_secret.api.arn]' in doc
    azure = code(API / "azure" / "main.tf")
    assign = re.search(r'resource "azurerm_role_assignment" "database_node_secret" \{(.*?)\n\}', azure, re.S).group(1)
    assert "scope              = azurerm_key_vault_secret.api.resource_versionless_id" in assign
    gcp = code(API / "gcp" / "main.tf")
    for role in ("secretAccessor", "secretVersionAdder"):
        assert gcp.count(f'role      = "roles/secretmanager.{role}"') >= 1
