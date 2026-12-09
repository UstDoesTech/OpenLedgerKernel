"""I-01wb: the private endpoints to a Lakebase cell's Databricks workspace on AWS.

OpenTofu runs in CI. These read the module as text, and the JSON files it reads as data.
"""
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INFRA = ROOT / "infra"
MODULE = INFRA / "modules" / "databricks-endpoints-aws"
LAYER = INFRA / "envs" / "uk" / "private-access"
FLOWS = json.loads((INFRA / "flows.json").read_text())
SERVICES = json.loads((INFRA / "databricks_privatelink.json").read_text())
GEOS = json.loads((INFRA / "geos.json").read_text())["geos"]


def code(path: Path) -> str:
    return "\n".join(l for l in path.read_text().splitlines() if not l.lstrip().startswith("#"))


def module_code() -> str:
    return "\n".join(code(p) for p in sorted(MODULE.glob("*.tf")))


def blocks(src: str, kind: str, label: str = None):
    """The bodies of top-level `kind "type" "name" {` blocks, by name."""
    out = {}
    for m in re.finditer(rf'^{kind}\s+"([^"]+)"\s+"([^"]+)"\s*\{{', src, re.M):
        depth, i = 1, m.end()
        while depth:
            depth += {"{": 1, "}": -1}.get(src[i], 0)
            i += 1
        out[(m.group(1), m.group(2))] = src[m.end() : i - 1]
    return out


# ---- flows.json: the one flow into each endpoint ---------------------------------------------


def test_each_endpoint_has_exactly_one_flow_and_it_comes_from_the_api_tier():
    flows = FLOWS["endpoint_flows"]
    assert {f["destination"] for f in flows} == {"databricks_workspace_endpoint", "databricks_performance_endpoint"}
    assert len(flows) == len({f["destination"] for f in flows}), "two flows into one endpoint"
    assert {f["source"] for f in flows} == {"api"}


def test_the_database_connection_is_on_the_postgres_port_and_the_workspace_api_is_on_443():
    by = {f["destination"]: f for f in FLOWS["endpoint_flows"]}
    perf = by["databricks_performance_endpoint"]
    assert perf["port"] == "postgres" and FLOWS["ports"]["postgres"] == 5432
    work = by["databricks_workspace_endpoint"]
    assert FLOWS["endpoint_ports"][work["port"]] == 443


def test_endpoint_flows_do_not_change_what_the_interconnect_reads():
    # The interconnect reads only ports and flows. A port nothing in flows uses is refused there.
    assert all(f["destination"] in {"cell", "control_plane", "api"} for f in FLOWS["flows"])
    assert not set(FLOWS["endpoint_ports"]) & set(FLOWS["ports"])
    assert {f["port"] for f in FLOWS["flows"]} == set(FLOWS["ports"])


# ---- the module: nothing unless asked, and no other way in ----------------------------------


def test_the_module_makes_nothing_for_a_region_it_has_no_names_for_and_refuses_it():
    src = module_code()
    assert "local.region_services == null ? {}" in src
    for (kind, name), body in blocks(src, "resource").items():
        if name in {"databricks", "to_databricks"}:
            assert "for_each = local.databricks_endpoints" in body, (kind, name)


def test_the_layer_calls_it_only_when_asked_and_asks_for_nothing_by_default():
    variables = code(LAYER / "variables.tf")
    assert re.search(r'variable "databricks_private_link" \{[^}]*type\s*=\s*bool[^}]*default\s*=\s*false', variables, re.S)
    main = code(LAYER / "main.tf")
    call = re.search(r'module "databricks_endpoints_aws" \{(.*?)\n\}', main, re.S).group(1)
    assert "count  = var.databricks_private_link ? 1 : 0" in call


def test_a_cell_that_is_not_lakebase_gets_the_network_it_has_today():
    # The registry module is untouched and the layer's other inputs and outputs are as they were.
    main = code(LAYER / "main.tf")
    registry = re.search(r'module "private_access_aws" \{(.*?)\n\}', main, re.S).group(1)
    assert "databricks" not in registry
    assert "databricks" not in module_code_of(INFRA / "modules" / "private-access-aws")


def module_code_of(path: Path) -> str:
    return "\n".join(code(p) for p in sorted(path.glob("*.tf")))


def test_the_endpoints_ingress_is_from_the_api_tiers_group_only_on_the_flows_port():
    src = module_code()
    ingress = blocks(src, "resource")[("aws_vpc_security_group_ingress_rule", "databricks")]
    assert "referenced_security_group_id = var.client_security_group_id" in ingress
    assert "cidr" not in ingress and "prefix_list" not in ingress, "a range or a list would let more reach it"
    assert "from_port                    = each.value.port" in ingress and "to_port                      = each.value.port" in ingress


def test_the_endpoints_have_no_egress_rule_and_no_route_to_the_internet():
    src = module_code()
    egress = blocks(src, "resource")[("aws_vpc_security_group_egress_rule", "to_databricks")]
    # The only egress rule is on the API tier's group, towards an endpoint's group.
    assert "security_group_id            = var.client_security_group_id" in egress
    assert "referenced_security_group_id = aws_security_group.databricks[each.key].id" in egress
    sg = blocks(src, "resource")[("aws_security_group", "databricks")]
    assert "egress" not in sg and "ingress" not in sg, "rules are separate resources; none is inline"
    for forbidden in ("aws_route\"", "aws_internet_gateway", "aws_nat_gateway", "aws_eip", "0.0.0.0/0", "::/0", "associate_public"):
        assert forbidden not in src, forbidden
    endpoint = blocks(src, "resource")[("aws_vpc_endpoint", "databricks")]
    assert 'vpc_endpoint_type   = "Interface"' in endpoint
    assert "subnet_ids          = var.subnet_ids" in endpoint


def test_the_layer_places_the_endpoints_in_the_api_tier_and_names_its_group_as_the_client():
    main = code(LAYER / "main.tf")
    assert 'subnet_ids               = local.network.aws.subnet_ids["api"]' in main
    assert 'client_security_group_id = local.network.aws.security_group_ids["api"]' in main


def test_every_flow_into_the_endpoints_comes_from_the_flows_file_not_from_the_module():
    src = module_code()
    assert not re.search(r"\b(5432|443)\b", code(MODULE / "main.tf").replace("from_port", "").replace("to_port", "")), "ports live in flows.json"
    assert "local.flow_file.endpoint_flows" in src


def test_only_the_api_tiers_group_is_a_client():
    src = module_code()
    assert src.count("var.client_security_group_id") == 2  # the ingress source and the egress group
    assert "aws_security_group.clients" not in src, "the registry clients group is not a client of Databricks"


# ---- service names -------------------------------------------------------------------------


def test_service_names_are_listed_only_for_the_regions_the_geos_use():
    allowed = {r for geo in GEOS.values() for r in geo["aws"]}
    assert set(SERVICES["aws"]) <= allowed
    assert "eu-west-2" in SERVICES["aws"]


@pytest.mark.parametrize("region", sorted(SERVICES["aws"]))
def test_each_region_names_both_endpoint_services_in_that_region(region):
    names = SERVICES["aws"][region]
    assert set(names) == {"workspace", "performance_intensive"}
    for service in names.values():
        assert re.fullmatch(rf"com\.amazonaws\.vpce\.{region}\.vpce-svc-[0-9a-f]{{17}}", service), service
    assert names["workspace"] != names["performance_intensive"]


def test_a_region_without_service_names_is_refused_not_guessed():
    src = module_code()
    assert "try(local.endpoint_file.aws[var.region], null)" in src
    assert "precondition" in src and "local.region_services != null" in src


def test_the_outputs_let_the_workspace_layer_register_the_endpoints():
    assert 'output "endpoint_ids"' in code(MODULE / "outputs.tf")
    assert 'output "databricks_endpoint_ids"' in code(LAYER / "outputs.tf")
