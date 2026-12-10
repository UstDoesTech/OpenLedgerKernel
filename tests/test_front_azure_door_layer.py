"""S-16b: the api and public-name layers use Azure Front Door for the Azure cell, in both environments.

Text checks of the layers, which OpenTofu validates in CI. The module is tested in test_api_front_azure_door.py."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
ENVS = ROOT / "infra" / "envs"


def read(env, layer, name):
    return (ENVS / env / layer / name).read_text()


def module_body(text, name):
    return text.split(f'module "{name}" {{')[1].split("\n}\n")[0]


@pytest.mark.parametrize("env", ["uk", "europe"])
def test_the_api_layer_makes_front_door_for_the_azure_cell(env):
    main = read(env, "api", "main.tf")
    door = module_body(main, "front_azure_door")
    assert 'source = "../../../modules/api-front-azure-door"' in door
    assert "count  = local.front_azure ? 1 : 0" in door
    assert 'front_azure         = var.front_azure_enabled && var.front_domain_name != ""' in main
    # The origin is the machine's public address, checked against the public name's certificate (D-37).
    assert "origin_host_name                = module.api_azure.public_address" in door
    assert "origin_host_header              = var.front_domain_name" in door
    assert "certificate_ready               = var.front_azure_certificate_ready" in door
    assert "key_vault_certificate_name      = var.front_azure_certificate_name" in door
    assert '.vault.azure.net/certificates/${var.front_azure_certificate_name}"' in door
    assert "client_cidrs                    = var.edge_client_cidrs" in door
    assert "open_to_internet                = var.open_to_internet" in door
    assert 'api_network_security_group_name = local.network.azure.network_security_group_names["api"]' in door


@pytest.mark.parametrize("env", ["uk", "europe"])
def test_the_azure_machine_is_public_only_behind_front_door_and_is_told_its_id_and_certificate(env):
    azure = module_body(read(env, "api", "main.tf"), "api_azure")
    assert "public_address               = local.front_azure" in azure
    assert "public_certificate           = local.front_azure && var.front_azure_certificate_ready" in azure
    assert 'front_door_id                = local.front_azure ? module.front_azure_door[0].front_door_id : ""' in azure
    assert "var.front_azure_proxy_cidrs" in azure


@pytest.mark.parametrize("env", ["uk", "europe"])
def test_the_whole_internet_needs_front_doors_ranges(env):
    main = read(env, "api", "main.tf")
    guard = main.split('resource "terraform_data" "front_azure_guard"')[1].split("\n}\n")[0]
    assert "local.front_azure && var.open_to_internet" in guard
    assert "length(var.front_azure_proxy_cidrs) > 0" in guard


@pytest.mark.parametrize("env", ["uk", "europe"])
def test_the_old_gateway_is_kept_only_behind_its_own_off_switch_so_the_name_has_no_gap(env):
    main = read(env, "api", "main.tf")
    assert "front_azure_gateway = var.front_azure_gateway_enabled && var.front_domain_name" in main
    assert "count  = local.front_azure_gateway ? 1 : 0" in module_body(main, "front_azure")
    variables = read(env, "api", "variables.tf")
    block = variables.split('variable "front_azure_gateway_enabled"')[1].split("\n}\n")[0]
    assert "default     = false" in block


@pytest.mark.parametrize("env", ["uk", "europe"])
def test_the_outputs_give_the_name_the_endpoint_and_hold_no_credential(env):
    out = read(env, "api", "outputs.tf")
    block = out.split('output "front_azure_door"')[1].split("\n}\n")[0]
    for field in ("address", "domain_validation_token", "front_door_id", "key_exchange_groups"):
        assert field in block
    assert "module.front_azure_door[0].endpoint_host_name" in block
    assert not re.search(r"password|secret_value|private_key", block, re.I)
    assert 'output "front_azure"' in out, "the gateway's output stays while it stands"


@pytest.mark.parametrize("env", ["uk", "europe"])
def test_the_public_name_points_at_front_door_and_keeps_the_gateway_until_there_is_an_endpoint(env):
    main = read(env, "public-name", "main.tf")
    assert 'front_azure_door = try(local.outputs.front_azure_door, null)' in main
    assert '"azure" = local.azure_door != "" ? local.azure_door : local.azure_gateway' in main
    assert "frontdoor_validation_token = local.front_azure_door == null ? \"\" : local.front_azure_door.domain_validation_token" in main


def test_the_public_name_module_makes_the_validation_record_beside_the_name_only_when_given_a_token():
    main = (ROOT / "infra" / "modules" / "public-name" / "main.tf").read_text()
    record = main.split('resource "cloudflare_dns_record" "frontdoor_validation"')[1].split("\n}\n")[0]
    assert 'var.frontdoor_validation_token != ""' in record and "local.on == 1" in record
    assert 'name    = "_dnsauth.${var.name}"' in record and 'type    = "TXT"' in record
    variable = (ROOT / "infra" / "modules" / "public-name" / "variables.tf").read_text().split('variable "frontdoor_validation_token"')[1]
    assert 'default     = ""' in variable.split("\n}\n")[0]


@pytest.mark.parametrize("layer", ["api", "public-name"])
def test_europe_has_the_same_layer_files_as_the_uk(layer):
    for path in sorted((ENVS / "uk" / layer).glob("*.tf")):
        assert path.read_text() == (ENVS / "europe" / layer / path.name).read_text(), path.name


def test_the_runbook_says_how_to_turn_it_on_check_the_group_and_remove_the_gateway_with_no_gap():
    text = (ROOT / "docs" / "runbooks" / "public-name.md").read_text()
    section = text.split("## Azure Front Door replaces the Azure gateway (S-16b)")[1].split("\n## ")[0]
    for needle in ("TF_VAR_front_azure_gateway_enabled", "TF_VAR_front_azure_enabled", "front_azure_certificate_ready",
                   "X25519MLKEM768", "Remove the gateway", "no gap", "_dnsauth", "front_azure_proxy_cidrs"):
        assert needle in section, needle
    assert section.index("Keep the gateway") < section.index("Make Front Door") < section.index("Point the name") < section.index("Remove the gateway")
