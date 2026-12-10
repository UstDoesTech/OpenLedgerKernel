"""S-16a: the Azure Front Door module (D-35, D-36), checked without a cloud account.

OpenTofu's own checks (fmt, validate) run in CI. These hold the rules a plan would otherwise have to be
read for: HTTPS only, the post-quantum key exchange policy with classical groups kept, the certificate
read from a Key Vault certificate, who may connect, the rate limit, and that nothing is made until the
certificate is ready."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "infra" / "modules" / "api-front-azure-door"


def code(path):
    return re.sub(r"(?m)^\s*#.*$", "", path.read_text())


def resource(text, kind, name):
    m = re.search(rf'resource "{kind}" "{name}" \{{', text)
    assert m, f"{kind}.{name} is not made"
    depth, i = 1, m.end()
    while depth:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    return text[m.start():i]


def variable(text, name):
    return resource(text.replace(f'variable "{name}"', f'resource "variable" "{name}"'), "variable", name)


MAIN = code(MODULE / "main.tf")
VARS = code(MODULE / "variables.tf")
RAW = (MODULE / "main.tf").read_text()
ROUTE = resource(MAIN, "azurerm_cdn_frontdoor_route", "api")
EXCHANGE = resource(MAIN, "azapi_update_resource", "key_exchange")


def test_the_module_has_the_standard_files():
    for f in ("main.tf", "variables.tf", "outputs.tf", "versions.tf"):
        assert (MODULE / f).is_file(), f


def test_it_takes_https_only_sends_to_the_origin_over_https_and_serves_no_default_name():
    assert 'supported_protocols             = ["Https"]' in ROUTE
    assert 'forwarding_protocol             = "HttpsOnly"' in ROUTE
    assert "https_redirect_enabled          = false" in ROUTE, "no port 80 is served, so nothing is redirected"
    assert "link_to_default_domain          = false" in ROUTE, "the azurefd.net name is not routed"
    origin = resource(MAIN, "azurerm_cdn_frontdoor_origin", "api")
    assert "https_port                     = var.api_port" in origin
    assert "certificate_name_check_enabled = var.origin_certificate_name_check" in origin
    assert variable(VARS, "origin_certificate_name_check").count("default     = true") == 1
    probe = resource(MAIN, "azurerm_cdn_frontdoor_origin_group", "api")
    assert 'protocol            = "Https"' in probe and 'path                = "/healthz"' in probe


def test_the_key_exchange_policy_offers_the_hybrid_group_first_and_keeps_classical_groups():
    assert 'type        = "Microsoft.Cdn/profiles/customDomains@2026-07-01"' in EXCHANGE
    assert 'serverTlsGroupPolicy = "Custom"' in EXCHANGE
    assert "serverTlsGroups      = local.key_exchange_groups" in EXCHANGE
    groups = re.search(r"key_exchange_groups = \[([^\]]*)\]", MAIN).group(1)
    groups = re.findall(r'"([^"]+)"', groups)
    assert groups[0] == "X25519MLKEM768", "the hybrid group is first"
    classical = {"prime256v1", "secp384r1", "secp521r1", "X25519"}
    assert classical & set(groups), "TLS 1.2 clients need a classical group, because hybrid groups need TLS 1.3"
    assert set(groups) <= classical | {"X25519MLKEM768", "SecP256r1MLKEM768", "SecP384r1MLKEM1024"}
    domain = resource(MAIN, "azurerm_cdn_frontdoor_custom_domain", "this")
    assert 'minimum_tls_version     = "TLS12"' in domain, "TLS 1.2 is the floor"
    assert 'certificate_type        = "CustomerCertificate"' in domain
    assert "azapi_update_resource.key_exchange" in ROUTE, "the route waits for the policy"


def test_the_checked_date_is_recorded_for_the_policy():
    assert "Checked\n# 2026-12-10" in RAW or "Checked 2026-12-10" in RAW


def test_the_certificate_is_a_vault_certificate_front_door_reads_with_its_own_identity_and_nothing_else():
    profile = resource(MAIN, "azurerm_cdn_frontdoor_profile", "this")
    assert 'sku_name            = "Standard_AzureFrontDoor"' in profile and 'type = "SystemAssigned"' in profile
    role = resource(MAIN, "azurerm_role_assignment", "certificate")
    assert 'role_definition_name = "Key Vault Secrets User"' in role
    assert '"${var.key_vault_id}/secrets/${var.key_vault_certificate_name}"' in role, "scoped to the one certificate"
    secret = resource(MAIN, "azurerm_cdn_frontdoor_secret", "certificate")
    assert "key_vault_certificate_id = var.key_vault_certificate_id" in secret
    for forbidden in ("pfx", "private_key", "azurerm_key_vault_certificate", "tls_private_key", "value  "):
        assert forbidden not in MAIN, forbidden


def test_only_front_doors_service_tag_may_reach_the_api_and_only_on_its_port():
    rule = resource(MAIN, "azurerm_network_security_rule", "from_front_door")
    assert 'source_address_prefix        = "AzureFrontDoor.Backend"' in rule
    assert 'destination_port_range       = tostring(var.api_port)' in rule
    assert "destination_address_prefixes = var.api_subnet_cidrs" in rule
    assert 'access                       = "Allow"' in rule and 'direction                    = "Inbound"' in rule
    assert "0.0.0.0/0" not in MAIN and '"*"' not in re.sub(r"source_port_range\s+= \"\*\"", "", rule)


def test_the_firewall_blocks_unlisted_addresses_and_limits_each_address_and_is_attached():
    policy = resource(MAIN, "azurerm_cdn_frontdoor_firewall_policy", "this")
    assert 'mode                = "Prevention"' in policy and "enabled             = true" in policy
    assert 'name     = "BlockUnlisted"' in policy and 'action   = "Block"' in policy
    assert 'negation_condition = true' in policy and 'match_variable     = "RemoteAddr"' in policy
    assert 'type                           = "RateLimitRule"' in policy
    assert "rate_limit_threshold           = var.rate_limit" in policy
    attach = resource(MAIN, "azurerm_cdn_frontdoor_security_policy", "this")
    assert "azurerm_cdn_frontdoor_firewall_policy.this[0].id" in attach
    assert "azurerm_cdn_frontdoor_custom_domain.this[0].id" in attach


def test_nothing_is_open_by_default_and_the_whole_internet_is_a_switch_of_its_own():
    assert "default     = []" in variable(VARS, "client_cidrs")
    assert "default     = false" in variable(VARS, "open_to_internet")
    assert "0.0.0.0/0 and ::/0 are refused" in variable(VARS, "client_cidrs")
    assert "default     = false" in variable(VARS, "certificate_ready")


def test_every_resource_waits_for_the_certificate():
    for kind, name in re.findall(r'resource "(\w+)" "(\w+)" \{', MAIN):
        assert "count = local.live" in resource(MAIN, kind, name), f"{kind}.{name} is made before the certificate is ready"


def test_the_outputs_give_what_the_public_name_the_dns_proof_and_the_api_need_and_no_secret():
    outputs = code(MODULE / "outputs.tf")
    for name in ("endpoint_host_name", "domain_validation_token", "front_door_id", "key_exchange_groups", "firewall_policy_attached"):
        assert f'output "{name}"' in outputs, name
    assert not re.search(r"(?i)(password|private_key|secret_value)", outputs)


def test_the_azapi_provider_is_pinned_once_and_in_the_module():
    pins = json.loads((ROOT / "infra" / "providers.json").read_text())
    assert pins["azapi"] == {"source": "azure/azapi", "version": "~> 2.0"}
    assert '"~> 2.0"' in (MODULE / "versions.tf").read_text()
