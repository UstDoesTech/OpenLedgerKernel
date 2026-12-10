"""I-06b: the gateway in front of the Azure API (D-30, D-31), checked without a cloud account.

OpenTofu's own checks (fmt, validate) run in CI. These hold the rules a plan would otherwise have to be
read for: HTTPS only, the certificate from a Key Vault secret nothing sets, who may connect, what the
groups allow, the rate limit, that the API is told which ranges are the gateway's, and that the public
name reads the address from the api layer."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "infra" / "modules" / "api-front-azure"
LAYER = ROOT / "infra" / "envs" / "uk" / "api"
NAME_LAYER = ROOT / "infra" / "envs" / "uk" / "public-name"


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
LAYER_MAIN = code(LAYER / "main.tf")
GATEWAY = resource(MAIN, "azurerm_application_gateway", "this")
POLICY = resource(MAIN, "azurerm_web_application_firewall_policy", "this")


def test_the_module_has_the_standard_files():
    for f in ("main.tf", "variables.tf", "outputs.tf", "versions.tf"):
        assert (MODULE / f).is_file(), f


def test_it_takes_https_on_443_only_with_a_current_tls_floor():
    assert GATEWAY.count("frontend_port {") == 1 and "port = 443" in GATEWAY
    assert 'protocol                       = "Https"' in GATEWAY and 'protocol                       = "Http"' not in GATEWAY
    assert GATEWAY.count("http_listener {") == 1, "no listener on port 80, and no other"
    assert "redirect_configuration" not in GATEWAY
    assert 'policy_name = "AppGwSslPolicy20220101S"' in GATEWAY and 'policy_type = "Predefined"' in GATEWAY
    assert 'name = "WAF_v2"' in GATEWAY and 'tier = "WAF_v2"' in GATEWAY
    assert "host_name                      = var.domain_name" in GATEWAY


def test_the_certificate_is_a_vault_secret_that_nothing_here_sets_and_only_the_gateway_may_read():
    secret = resource(MAIN, "azurerm_key_vault_secret", "certificate")
    assert "ignore_changes = [value]" in secret, "the renewal workflow's versions are never overwritten"
    assert 'value        = "e30="' in secret, "a placeholder, never a certificate"
    assert "versionless_id" in GATEWAY and "azurerm_key_vault_secret.certificate.versionless_id" in GATEWAY
    role = resource(MAIN, "azurerm_role_assignment", "certificate")
    assert 'scope                = "${var.key_vault_id}/secrets/${azurerm_key_vault_secret.certificate.name}"' in role, "one secret, not the vault"
    assert 'role_definition_name = "Key Vault Secrets User"' in role
    assert "principal_id         = azurerm_user_assigned_identity.gateway.principal_id" in role
    for forbidden in ("pfx", "private_key", "azurerm_key_vault_certificate", "tls_private_key"):
        assert forbidden not in MAIN
    out = code(MODULE / "outputs.tf")
    assert "azurerm_key_vault_secret.certificate.name" in out and ".value" not in out


def test_it_is_made_in_two_steps_and_only_the_secret_and_identity_come_first():
    assert "live = var.certificate_ready ? 1 : 0" in MAIN
    for kind, name in [
        ("azurerm_application_gateway", "this"),
        ("azurerm_web_application_firewall_policy", "this"),
        ("azurerm_public_ip", "this"),
        ("azurerm_network_security_rule", "clients"),
        ("azurerm_network_security_rule", "to_api"),
        ("azurerm_network_security_rule", "from_edge"),
    ]:
        assert "count = local.live" in resource(MAIN, kind, name), name
    for kind, name in [("azurerm_key_vault_secret", "certificate"), ("azurerm_user_assigned_identity", "gateway"), ("azurerm_role_assignment", "certificate")]:
        assert "count" not in resource(MAIN, kind, name).split("\n", 1)[1].split("=")[0], name
    assert re.search(r"default\s+= false", variable(VARS, "certificate_ready"))


def test_the_backend_is_https_checked_against_the_authority_and_probes_healthz():
    settings = GATEWAY.split("backend_http_settings {")[1].split("\n  }\n")[0]
    assert 'protocol                            = "Https"' in settings
    assert 'trusted_root_certificate_names      = ["api-authority"]' in settings
    assert 'trusted_root_certificate {' in GATEWAY and "data = var.backend_root_certificate" in GATEWAY
    probe = GATEWAY.split("probe {")[1].split("\n  }\n")[0]
    assert 'path                                      = "/healthz"' in probe and 'protocol                                  = "Https"' in probe
    assert 'status_code = ["200"]' in probe
    assert "ip_addresses = [var.api_address]" in GATEWAY, "one backend: the machine's private address"
    assert "backend_root_certificate != \"\"" in GATEWAY, "no gateway without the authority's certificate"


def test_the_callers_address_reaches_the_service_without_a_port():
    assert 'header_name  = "X-Forwarded-For"' in GATEWAY
    assert 'header_value = "{var_add_x_forwarded_for_proxy}"' in GATEWAY
    assert "rewrite_rule_set_name      = local.rewrite" in GATEWAY


def test_the_edge_group_gets_only_the_rules_the_gateway_needs():
    rules = re.findall(r'resource "azurerm_network_security_rule" "(\w+)"', MAIN)
    assert rules == ["clients", "gateway_manager", "azure_load_balancer", "to_api", "to_internet", "to_vault", "from_edge"]
    clients = resource(MAIN, "azurerm_network_security_rule", "clients")
    assert 'destination_port_range       = "443"' in clients and 'direction                    = "Inbound"' in clients
    assert 'source_address_prefix        = var.open_to_internet ? "Internet" : null' in clients
    assert "source_address_prefixes      = var.open_to_internet ? null : var.client_cidrs" in clients
    to_api = resource(MAIN, "azurerm_network_security_rule", "to_api")
    assert "destination_port_range       = tostring(var.api_port)" in to_api
    assert "destination_address_prefixes = var.api_subnet_cidrs" in to_api, "the API tier and nowhere else inside the network"
    from_edge = resource(MAIN, "azurerm_network_security_rule", "from_edge")
    assert "network_security_group_name  = var.api_network_security_group_name" in from_edge
    assert "destination_port_range       = tostring(var.api_port)" in from_edge
    assert "source_address_prefixes      = var.edge_subnet_cidrs" in from_edge
    # Every rule sits below the baseline's catch-all at 4096.
    for p in re.findall(r"priority\s+= (\d+)", "\n".join(resource(MAIN, "azurerm_network_security_rule", r) for r in rules)):
        assert int(p) < 4096


def test_the_whole_internet_is_refused_in_the_list_and_only_taken_by_the_switch():
    cidrs = variable(VARS, "client_cidrs")
    assert 'can(cidrhost(c, 0)) && !strcontains(c, ":") && tonumber(split("/", c)[1]) >= 8' in cidrs
    assert re.search(r"default\s+= \[\]", cidrs)
    assert re.search(r"default\s+= false", variable(VARS, "open_to_internet"))
    assert "0.0.0.0/0" not in MAIN and "::/0" not in MAIN
    assert "client_cidrs                     = var.edge_client_cidrs" in LAYER_MAIN
    assert "open_to_internet                 = var.open_to_internet" in LAYER_MAIN


def test_an_address_that_is_not_listed_is_blocked_and_each_address_has_a_rate_limit():
    assert 'mode    = "Prevention"' in POLICY and "enabled = true" in POLICY
    unlisted = POLICY.split('name      = "BlockUnlisted"')[1].split("custom_rules {")[0]
    assert 'action    = "Block"' in unlisted and "negation_condition = true" in unlisted
    assert 'variable_name = "RemoteAddr"' in unlisted and "match_values       = var.client_cidrs" in unlisted
    assert "for_each = var.open_to_internet ? [] : [1]" in POLICY
    # With no list and no switch, every request is blocked.
    assert "length(var.client_cidrs) > 0 ? [] : [1]" in POLICY
    rate = POLICY.split('name                 = "LimitEachAddress"')[1]
    assert 'rule_type            = "RateLimitRule"' in rate and 'action               = "Block"' in rate
    assert "rate_limit_threshold = var.rate_limit" in rate and "rate_limit_duration  = local.rate_window" in rate
    assert 'group_rate_limit_by  = "ClientAddr"' in rate
    assert "firewall_policy_id  = azurerm_web_application_firewall_policy.this[0].id" in GATEWAY
    assert "OWASP" in POLICY


def test_the_rate_limit_and_window_have_limits():
    limit = variable(VARS, "rate_limit")
    assert re.search(r"default\s+= 300", limit) and "var.rate_limit >= 10 && var.rate_limit <= 20000" in limit
    assert "contains([60, 300], var.rate_window_seconds)" in variable(VARS, "rate_window_seconds")


def test_the_front_is_off_until_a_person_turns_it_on_and_gives_a_name():
    vars_ = code(LAYER / "variables.tf")
    # The old gateway is kept only behind its own switch, off by default, while the name moves to Front Door (S-16b).
    assert re.search(r"default\s+= false", variable(vars_, "front_azure_gateway_enabled"))
    assert re.search(r"default\s+= false", variable(vars_, "front_azure_certificate_ready"))
    assert 'front_azure_gateway = var.front_azure_gateway_enabled && var.front_domain_name != ""' in LAYER_MAIN
    mod = LAYER_MAIN.split('module "front_azure" {')[1].split("\n}\n")[0]
    assert "count  = local.front_azure_gateway ? 1 : 0" in mod
    assert "certificate_ready                = var.front_azure_certificate_ready" in mod
    # The authority's certificate is public but a person gives it, so it is never written here.
    assert not re.search(r"BEGIN CERTIFICATE", LAYER_MAIN + (LAYER / "variables.tf").read_text())


def test_the_service_is_told_the_edge_subnets_are_its_proxy():
    azure = LAYER_MAIN.split('module "api_azure"')[1].split("\nmodule")[0]
    assert 'concat(local.front_azure_gateway ? local.plan.azure.subnets["edge"] : [], local.front_azure ? var.front_azure_proxy_cidrs : [])' in azure
    assert "trusted_proxy_cidrs = var.trusted_proxy_cidrs" in code(ROOT / "infra" / "modules" / "api" / "azure" / "main.tf")


def test_the_edge_tier_is_in_azures_network_and_has_no_rule_that_denies_the_internet():
    net = code(ROOT / "infra" / "modules" / "network-azure" / "main.tf")
    assert 'if !(pair[0] == "edge" && startswith(pair[1], "deny-internet"))' in net
    # It keeps both rules that deny everything else.
    assert '"deny-all-inbound"' in net and '"deny-all-outbound"' in net
    assert 'azurerm_network_security_group" "tier"' in net


def test_the_layer_prints_the_secret_name_and_address_and_nothing_else():
    block = code(LAYER / "outputs.tf").split('output "front_azure"')[1].split("\noutput")[0]
    assert "certificate_secret_name" in block and "address" in block and "firewall_policy_attached" in block
    assert "length(module.front_azure) == 0 ? null" in block
    for secret in ("token", "password", "certificate_value", "pfx", "private"):
        assert secret not in block


def test_the_public_name_reads_the_address_from_the_api_layer():
    main = code(NAME_LAYER / "main.tf")
    assert "local.outputs.front_azure" in main and "local.front_azure.address" in main
    assert 'if address != ""' in main
    assert not re.search(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", main)


def test_the_runbook_says_how_to_turn_it_on_and_take_it_away():
    text = (ROOT / "docs" / "runbooks" / "public-name.md").read_text()
    assert "TF_VAR_front_azure_enabled" in text and "TF_VAR_front_azure_certificate_ready" in text
    assert "front_azure" in text
    away = text.split("## Taking the Azure front away")[1].split("\n## ")[0]
    assert "TF_VAR_front_azure_enabled" in away
