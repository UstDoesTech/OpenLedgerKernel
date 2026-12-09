"""I-01wfa: one rule for each cloud's cell kind, Lakebase refused where it is not offered, and the workspace
layers gated by kind. The module's own behaviour is tested by infra/modules/cell-kinds/tests/kinds.tftest.hcl,
which CI runs with `tofu test`. These tests check that file covers every mixture, mirror the rule in Python
over the real region data, and check the layers use the module."""
import itertools
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INFRA = ROOT / "infra"
MODULE = INFRA / "modules" / "cell-kinds"
TFTEST = (MODULE / "tests" / "kinds.tftest.hcl").read_text()
ENV = INFRA / "envs" / "uk"
GEOS = json.loads((INFRA / "geos.json").read_text())
OFFERED = json.loads((INFRA / "lakebase_regions.json").read_text())["regions"]
KINDS = ["self_hosted", "managed", "lakebase"]
CLOUDS = ["aws", "azure", "gcp"]


def norm(region: str) -> str:
    return region.lower().replace("-", "")


def hcl(path: Path) -> str:
    return "\n".join(
        "\n".join(l for l in f.read_text().splitlines() if not l.lstrip().startswith("#"))
        for f in sorted(path.glob("*.tf"))
    )


def rule(geo: str, cell_kind: str, cell_kinds: dict):
    """The module's rule, in Python: (kinds, refused)."""
    kinds = {c: cell_kinds.get(c, cell_kind) for c in CLOUDS}
    regions = {c: GEOS["geos"][geo][c][0] for c in CLOUDS}
    refused = [f"{c} {regions[c]}" for c in CLOUDS if kinds[c] == "lakebase" and norm(regions[c]) not in {norm(r) for r in OFFERED[c]}]
    return kinds, refused


# ---- the module ---------------------------------------------------------------------------------


def test_the_module_reads_the_same_region_file_the_guard_reads_and_the_same_region_list():
    code = hcl(MODULE)
    assert "../../lakebase_regions.json" in code and 'source = "../regions"' in code
    assert "lookup(var.cell_kinds, cloud, var.cell_kind)" in code
    assert 'lower(replace(name, "-", ""))' in code and 'lower(replace(local.region[cloud], "-", ""))' in code


def test_the_module_allows_exactly_the_three_kinds_in_both_variables():
    code = hcl(MODULE)
    assert code.count('contains(["self_hosted", "managed", "lakebase"]') == 2
    assert 'default     = "self_hosted"' in code and "default     = {}" in code


def test_lakebase_is_refused_by_an_output_precondition_so_every_user_of_the_kinds_is_stopped():
    outputs = (MODULE / "outputs.tf").read_text()
    block = outputs[outputs.index('output "kinds"') : outputs.index('output "lakebase"')]
    assert "precondition" in block and "length(local.refused) == 0" in block


@pytest.mark.parametrize("mix", list(itertools.product(KINDS, repeat=3)), ids=lambda m: "-".join(m))
def test_the_tftest_file_has_a_run_for_every_mixture_and_expects_the_right_outcome(mix):
    a, b, c = mix
    run = re.search(rf'run "uk_{a}_{b}_{c}" \{{(.*?)\n\}}\n', TFTEST, re.S)
    assert run, f"no run for {mix}"
    body = run.group(1)
    assert f'cell_kinds = {{ aws = "{a}", azure = "{b}", gcp = "{c}" }}' in body
    kinds, refused = rule("uk", "self_hosted", {"aws": a, "azure": b, "gcp": c})
    if refused:
        assert "expect_failures = [output.kinds]" in body
    else:
        assert f'output.kinds == {{ aws = "{a}", azure = "{b}", gcp = "{c}" }}' in body


def test_the_real_region_data_gives_the_refusals_the_task_names():
    assert rule("uk", "self_hosted", {"gcp": "lakebase"})[1] == ["gcp europe-west2"], "Google Cloud London"
    assert rule("europe", "self_hosted", {"aws": "lakebase"})[1] == ["aws eu-north-1"], "AWS Stockholm"
    assert rule("europe", "self_hosted", {"gcp": "lakebase"})[1] == ["gcp europe-north1"], "Google Cloud Finland"
    for geo, cloud in (("uk", "aws"), ("uk", "azure"), ("europe", "azure")):
        assert rule(geo, "self_hosted", {cloud: "lakebase"})[1] == [], (geo, cloud)


def test_the_default_applies_to_clouds_not_named_and_a_named_cloud_wins():
    kinds, refused = rule("uk", "lakebase", {"gcp": "managed"})
    assert kinds == {"aws": "lakebase", "azure": "lakebase", "gcp": "managed"} and refused == []
    assert rule("uk", "lakebase", {})[1] == ["gcp europe-west2"]


def test_the_tftest_file_also_covers_the_default_the_europe_geo_and_bad_input():
    for name in (
        "default_kind_applies_to_a_cloud_cell_kinds_does_not_name",
        "an_empty_map_changes_nothing",
        "europe_refuses_lakebase_in_aws_stockholm",
        "europe_accepts_lakebase_in_azure_north_europe",
        "europe_refuses_lakebase_in_google_finland",
        "an_unknown_kind_is_refused",
        "an_unknown_cloud_is_refused",
    ):
        assert f'run "{name}"' in TFTEST, name


def test_every_tftest_run_is_in_a_file_ci_will_find():
    assert (MODULE / "tests" / "kinds.tftest.hcl").is_file()
    workflow = (ROOT / ".github" / "workflows" / "infra.yml").read_text()
    assert "*.tftest.hcl" in workflow and "tofu -chdir=\"$dir\" test" in workflow


# ---- the layers ---------------------------------------------------------------------------------


def test_no_layer_works_out_a_kind_for_itself():
    for layer in ENV.iterdir():
        if layer.is_dir():
            assert "lookup(var.cell_kinds" not in hcl(layer), layer.name


@pytest.mark.parametrize("cloud", ["aws", "azure"])
def test_each_workspace_layer_makes_something_only_for_a_lakebase_cloud(cloud):
    layer = ENV / f"workspace-{cloud}"
    code = hcl(layer)
    assert 'source = "../../../modules/cell-kinds"' in code
    assert f'enabled = module.kinds.lakebase["{cloud}"]' in code
    call = code[code.index('module "workspace"') :]
    assert "count  = local.enabled ? 1 : 0" in call.split("\n}\n")[0]
    outputs = hcl(layer).split('output "workspace_id"')[1]
    for name in ("workspace_id", "workspace_url", "private_link", "customer_managed_key"):
        assert f"module.workspace[*].{name}" in outputs, name
    for name in ("private_link", "customer_managed_key"):
        assert re.search(rf"one\(module\.workspace\[\*\]\.{name}\) == true", outputs), f"{name} must be false, not null, when there is no workspace"


def test_the_aws_workspace_layer_gates_its_endpoint_check_too():
    code = hcl(ENV / "workspace-aws")
    block = code[code.index('resource "terraform_data" "endpoints"') :].split("\n}\n")[0]
    assert "count = local.enabled ? 1 : 0" in block


@pytest.mark.parametrize("mix", [m for m in itertools.product(KINDS, repeat=3) if "lakebase" not in m[2]], ids=lambda m: "-".join(m))
def test_every_mixture_the_layers_accept_gives_a_workspace_only_to_its_lakebase_clouds(mix):
    kinds, refused = rule("uk", "self_hosted", dict(zip(CLOUDS, mix)))
    assert refused == []
    enabled = {c: kinds[c] == "lakebase" for c in CLOUDS}
    assert enabled == {"aws": mix[0] == "lakebase", "azure": mix[1] == "lakebase", "gcp": False}, "no workspace for Google Cloud or for a cloud that is not Lakebase"


def test_the_cells_layer_refuses_lakebase_only_for_google_cloud_and_checks_the_kinds_before_use():
    code = hcl(ENV / "cells")
    assert 'source = "../../../modules/cell-kinds"' in code
    block = code[code.index('resource "terraform_data" "kinds"') :].split("\n}\n")[0]
    assert 'module.kinds.kinds["gcp"] != "lakebase"' in block
    assert "kinds = terraform_data.kinds.output" in code, "every use reads the checked value"


@pytest.mark.parametrize("cloud", ["aws", "azure"])
def test_a_cell_is_made_by_its_own_clouds_kind_alone_so_a_change_replaces_that_cell_only(cloud):
    code = hcl(ENV / "cells")
    call = code[code.index(f'module "cell_{cloud}"') :].split("\n}\n")[0]
    assert f'count  = local.kinds["{cloud}"] == "lakebase" ? 0 : 1' in call
    others = [c for c in CLOUDS if c != cloud]
    assert not any(f'kinds["{o}"]' in call for o in others)
    assert re.search(rf"from\s*=\s*module\.cell_{cloud}\s+to\s*=\s*module\.cell_{cloud}\[0\]", code), "the cell keeps its state"


@pytest.mark.parametrize("cloud", ["aws", "azure"])
def test_a_lakebase_cell_is_read_from_that_clouds_lakebase_layer_state_not_variables(cloud):
    code = hcl(ENV / "cells")
    state = code[code.index('data "terraform_remote_state" "lakebase"') :].split("\n}\n")[0]
    assert 'key    = "${local.geo}/lakebase-${each.key}"' in state
    assert 'for cloud in ["aws", "azure"] : cloud if local.kinds[cloud] == "lakebase"' in state
    outputs = hcl(ENV / "cells").split('output "tenant"')[0]
    block = outputs[outputs.index(f"{cloud} = local.kinds"):]
    for name in ("host", "port", "secret_ref"):
        assert f'{name}' in block and f'local.lakebase["{cloud}"].{name}' in block


def test_a_lakebase_cell_is_refused_unless_its_layer_says_private_link_and_the_key_are_both_set():
    code = hcl(ENV / "cells")
    block = code[code.index('resource "terraform_data" "lakebase"') :].split("\n}\n")[0]
    assert "each.value.private_link == true && each.value.customer_managed_key == true" in block
    assert "each.value.host != null && each.value.project_id != null" in block


def test_no_databricks_credential_is_a_variable_or_a_value_in_the_cells_layer():
    layer = ENV / "cells"
    code = hcl(layer)
    assert 'provider "databricks"' not in code and "databricks/databricks" not in code
    for name in re.findall(r'^variable "([a-z_]+)"', code, flags=re.M):
        assert not re.search(r"databricks|client_secret|oauth|token", name), name
    assert "DATABRICKS_" not in code and "databricks_" not in code.replace("databricks_current", "")


def test_the_cell_output_has_the_same_shape_whoever_runs_the_cell():
    code = hcl(ENV / "cells")
    outputs = (ENV / "cells" / "outputs.tf").read_text()
    for cloud in ("aws", "azure"):
        lake = outputs[outputs.index(f"{cloud} = local.kinds") :].split("} : {")[0]
        for name in ("kind", "host", "port", "secret_ref", "nodes", "database_resource_id"):
            assert re.search(rf"^\s+{name}\s+=", lake, flags=re.M), (cloud, name)


def test_the_workspace_layers_still_need_the_account_secrets_even_for_a_cloud_that_is_not_lakebase():
    # Recorded, not wished away: see the pull request. The variables have no default, as I-01wi requires.
    for cloud in ("aws", "azure"):
        variables = (ENV / f"workspace-{cloud}" / "variables.tf").read_text()
        block = variables[variables.index('variable "owner_email"') :].split("\n}\n")[0]
        assert not re.search(r"^\s*default\s*=", block, flags=re.M)


# ---- every mixture across every layer that reads a kind (I-01wfe) -------------------------------------

LAKEBASE_LAYERS = ("workspace", "lakebase", "lakebase-access")


def made(mix):
    """What each layer makes for a mixture of kinds, from the rule and the gating the layers use."""
    kinds, refused = rule("uk", "self_hosted", dict(zip(CLOUDS, mix)))
    if refused or kinds["gcp"] == "lakebase":
        return None  # a layer stops before it makes anything
    out = {"cells": {c: kinds[c] != "lakebase" for c in CLOUDS}}
    for prefix in LAKEBASE_LAYERS:
        for cloud in ("aws", "azure"):
            out[f"{prefix}-{cloud}"] = kinds[cloud] == "lakebase"
    return out


def gating(layer: str, cloud: str) -> str:
    """The expression that decides whether a layer makes anything for a cloud, read from its HCL."""
    code = hcl(ENV / layer)
    if layer == "cells":
        call = code[code.index(f'module "cell_{cloud}"') :].split("\n}\n")[0]
        return re.search(r"count\s*=\s*(.+)", call).group(1).strip()
    return re.search(r"enabled\s*=\s*(module\.kinds\.lakebase\[\"\w+\"\])", code).group(1)


def test_every_layer_that_reads_a_kind_reads_it_from_the_one_module_and_for_its_own_cloud():
    for prefix in LAKEBASE_LAYERS:
        for cloud in ("aws", "azure"):
            assert gating(f"{prefix}-{cloud}", cloud) == f'module.kinds.lakebase["{cloud}"]', (prefix, cloud)
    for cloud in CLOUDS:
        assert gating("cells", cloud) == f'local.kinds["{cloud}"] == "lakebase" ? 0 : 1', cloud
    # No layer other than these reads a kind at all.
    readers = {p.name for p in ENV.iterdir() if p.is_dir() and "cell_kinds" in hcl(p)}
    assert readers == {"cells", *(f"{p}-{c}" for p in LAKEBASE_LAYERS for c in ("aws", "azure"))}


@pytest.mark.parametrize("mix", list(itertools.product(KINDS, repeat=3)), ids=lambda m: "-".join(m))
def test_every_mixture_makes_what_its_kinds_need_and_nothing_else(mix):
    plan = made(mix)
    lake = [c for c, k in zip(CLOUDS, mix) if k == "lakebase"]
    if plan is None:
        # Refused: Google Cloud has no Lakebase layer, and a region without Lakebase is refused by the module.
        assert "gcp" in lake or rule("uk", "self_hosted", dict(zip(CLOUDS, mix)))[1]
        return
    for cloud in ("aws", "azure"):
        on = cloud in lake
        # A Lakebase cloud has a workspace, a project and a principal and no cell module; any other has the cell module alone.
        assert plan[f"workspace-{cloud}"] == plan[f"lakebase-{cloud}"] == plan[f"lakebase-access-{cloud}"] == on
        assert plan["cells"][cloud] is (not on)
    assert plan["cells"]["gcp"] is True
    assert sum(plan[n] for n in plan if n != "cells") == 3 * len(lake), "one workspace, project and principal layer per Lakebase cloud"


def test_the_mixtures_the_uk_accepts_are_exactly_those_with_no_gcp_lakebase_cell():
    accepted = [m for m in itertools.product(KINDS, repeat=3) if made(m) is not None]
    assert len(accepted) == 18 and all(m[2] != "lakebase" for m in accepted)
