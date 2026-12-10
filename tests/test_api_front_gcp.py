"""I-06a: the load balancer in front of the Google Cloud API (D-30), checked without a cloud account.

OpenTofu's own checks (fmt, validate) run in CI. These hold the rules a plan would otherwise have to be
read for: HTTPS only, the health check, who may connect, what the firewall allows, the rate limit, that
the API is told which ranges are the front's, and that the public name reads the address from the api
layer."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "infra" / "modules" / "api-front-gcp"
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


def test_the_module_has_the_standard_files():
    for f in ("main.tf", "variables.tf", "outputs.tf", "versions.tf"):
        assert (MODULE / f).is_file(), f


def test_it_takes_https_on_443_only_with_a_current_tls_floor():
    rules = re.findall(r'resource "google_compute_global_forwarding_rule" "(\w+)"', MAIN)
    assert rules == ["https"], "there is no rule for port 80, and no other"
    rule = resource(MAIN, "google_compute_global_forwarding_rule", "https")
    assert 'port_range            = "443"' in rule and 'ip_protocol           = "TCP"' in rule
    assert 'load_balancing_scheme = "EXTERNAL_MANAGED"' in rule
    assert not re.search(r"\b80\b", MAIN)
    assert "google_compute_target_http_proxy" not in MAIN
    policy = resource(MAIN, "google_compute_ssl_policy", "this")
    assert 'min_tls_version           = "TLS_1_2"' in policy
    assert 'profile                   = "MODERN"' in policy


def test_the_certificate_is_google_managed_for_the_given_name_and_proved_by_a_dns_record():
    auth = resource(MAIN, "google_certificate_manager_dns_authorization", "this")
    assert "domain = var.domain_name" in auth
    cert = resource(MAIN, "google_certificate_manager_certificate", "this")
    assert "managed {" in cert and "domains            = [var.domain_name]" in cert
    assert "dns_authorizations = [google_certificate_manager_dns_authorization.this.id]" in cert
    out = code(MODULE / "outputs.tf")
    assert "dns_resource_record" in out
    proxy = resource(MAIN, "google_compute_target_https_proxy", "api")
    assert "certificate_map" in proxy and "ssl_certificates" not in proxy


def test_it_is_made_in_two_steps_and_only_the_certificate_comes_first():
    assert "live   = var.certificate_validated ? 1 : 0" in MAIN
    for kind, name in [
        ("google_compute_backend_service", "api"),
        ("google_compute_url_map", "api"),
        ("google_compute_target_https_proxy", "api"),
        ("google_compute_global_forwarding_rule", "https"),
        ("google_compute_firewall", "from_front"),
        ("google_compute_security_policy", "this"),
    ]:
        assert "count = local.live" in resource(MAIN, kind, name), name
    for kind in ("google_certificate_manager_dns_authorization", "google_certificate_manager_certificate"):
        assert "count" not in resource(MAIN, kind, "this")
    assert re.search(r"default\s+= false", variable(VARS, "certificate_validated"))


def test_the_backend_is_https_and_checks_healthz_so_a_cell_not_ready_takes_no_traffic():
    backend = resource(MAIN, "google_compute_backend_service", "api")
    assert 'protocol              = "HTTPS"' in backend
    assert "health_checks         = [google_compute_health_check.api[0].id]" in backend
    assert "security_policy       = google_compute_security_policy.this[0].id" in backend
    check = resource(MAIN, "google_compute_health_check", "api")
    assert 'request_path = "/healthz"' in check and "port         = var.api_port" in check
    group = resource(MAIN, "google_compute_instance_group", "api")
    assert "instances = [var.instance_self_link]" in group and "port = var.api_port" in group


def test_the_firewall_lets_googles_front_ends_reach_the_api_port_and_nothing_else():
    assert re.findall(r'resource "google_compute_firewall" "(\w+)"', MAIN) == ["from_front"]
    fw = resource(MAIN, "google_compute_firewall", "from_front")
    assert 'direction               = "INGRESS"' in fw
    assert "source_ranges           = local.google_front_ranges" in fw
    assert 'google_front_ranges = ["35.191.0.0/16", "130.211.0.0/22"]' in MAIN
    assert "target_service_accounts = [var.api_service_account_email]" in fw
    assert 'ports    = [tostring(var.api_port)]' in fw
    assert "0.0.0.0/0" not in MAIN and "::/0" not in MAIN.replace("::/0 ", "")


def test_everything_is_refused_unless_a_rule_allows_it_and_each_address_has_a_rate_limit():
    pol = resource(MAIN, "google_compute_security_policy", "this")
    default = pol.split("rule {", 1)[1].split("dynamic", 1)[0]
    assert 'action      = "deny(403)"' in default and "priority    = 2147483647" in default
    # Both allow rules throttle: an address that is allowed is still limited.
    assert pol.count('action      = "throttle"') == 2
    assert pol.count('enforce_on_key = "IP"') == 2 and pol.count('exceed_action  = "deny(429)"') == 2
    assert pol.count("count        = var.rate_limit") == 2
    assert pol.count("interval_sec = var.rate_window_seconds") == 2
    # Named ranges are used unless the deliberate switch is on, and the whole internet is only in that rule.
    assert "for_each = var.open_to_internet ? [] :" in pol and "for_each = var.open_to_internet ? [1] : []" in pol
    assert pol.count('src_ip_ranges = ["*"]') == 2, "the default refusal and the switch's rule"
    assert re.search(r"default\s+= false", variable(VARS, "open_to_internet"))


def test_the_whole_internet_is_refused_in_the_list_and_only_taken_by_the_switch():
    cidrs = variable(VARS, "client_cidrs")
    assert 'can(cidrhost(c, 0)) && !strcontains(c, ":") && tonumber(split("/", c)[1]) >= 8' in cidrs
    assert re.search(r"default\s+= \[\]", cidrs)
    assert "client_cidrs              = var.edge_client_cidrs" in LAYER_MAIN
    assert "open_to_internet          = var.open_to_internet" in LAYER_MAIN
    assert re.search(r"default\s+= false", variable(code(LAYER / "variables.tf"), "open_to_internet"))


def test_the_rate_limit_and_window_have_limits():
    limit = variable(VARS, "rate_limit")
    assert re.search(r"default\s+= 300", limit) and "var.rate_limit >= 10 && var.rate_limit <= 20000" in limit
    window = variable(VARS, "rate_window_seconds")
    assert "contains([60, 120, 300, 600], var.rate_window_seconds)" in window


def test_the_front_is_off_until_a_person_turns_it_on_and_gives_a_name():
    vars_ = code(LAYER / "variables.tf")
    assert re.search(r"default\s+= false", variable(vars_, "front_gcp_enabled"))
    assert re.search(r"default\s+= false", variable(vars_, "front_gcp_certificate_validated"))
    assert 'front_gcp = var.front_gcp_enabled && var.front_domain_name != ""' in LAYER_MAIN
    for kind, name in [("google_compute_global_address", "front_gcp")]:
        assert "count = local.front_gcp ? 1 : 0" in resource(LAYER_MAIN, kind, name)
    mod = LAYER_MAIN.split('module "front_gcp" {')[1].split("\n}\n")[0]
    assert "count  = local.front_gcp ? 1 : 0" in mod
    assert "certificate_validated     = var.front_gcp_certificate_validated" in mod


def test_the_service_is_told_the_fronts_ranges_and_its_own_address_so_each_caller_keeps_a_limit():
    # Google adds the load balancer's own address to X-Forwarded-For. The service reads from the right and
    # stops at the first address that is not trusted, so that address must be trusted too.
    assert '["35.191.0.0/16", "130.211.0.0/22"]' in LAYER_MAIN
    assert '"${google_compute_global_address.front_gcp[0].address}/32"' in LAYER_MAIN
    gcp = LAYER_MAIN.split('module "api_gcp"')[1].split("\nmodule")[0]
    assert "trusted_proxy_cidrs     = local.front_gcp_proxies" in gcp
    assert "local.front_gcp ? concat(" in LAYER_MAIN and ": []" in LAYER_MAIN, "none when the front is off"
    machine = code(ROOT / "infra" / "modules" / "api" / "gcp" / "main.tf")
    assert "trusted_proxy_cidrs = var.trusted_proxy_cidrs" in machine
    assert "/0" not in LAYER_MAIN.split("front_gcp_proxies =")[1].split("\n")[0].replace("/16", "").replace("/22", "").replace("/32", "")
    # The address is reserved in the layer, so there is no cycle between the machine and the front.
    assert "google_compute_global_address" not in MAIN


def test_the_layer_prints_the_record_and_address_and_nothing_else():
    out = code(LAYER / "outputs.tf")
    block = out.split('output "front_gcp"')[1].split("\noutput")[0]
    assert "certificate_validation_record" in block and "address" in block and "security_policy_attached" in block
    assert "length(module.front_gcp) == 0 ? null" in block
    for secret in ("token", "secret", "password", "key"):
        assert secret not in block.replace("security_policy_attached", "")


def test_the_public_name_reads_the_address_from_the_api_layer_and_skips_a_cell_with_none():
    main = code(NAME_LAYER / "main.tf")
    assert "local.outputs.front_gcp" in main and "local.front_gcp.address" in main
    assert "local.front.load_balancer_dns_name" in main
    assert "if address != \"\"" in main, "an address that does not exist yet is no target"
    assert "var.additional_targets" in main
    # No address is typed by hand: nothing in the layer holds an IP address.
    assert not re.search(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", main)


def test_the_runbook_says_how_to_turn_it_on_and_take_it_away():
    text = (ROOT / "docs" / "runbooks" / "public-name.md").read_text()
    assert "TF_VAR_front_gcp_enabled" in text and "TF_VAR_front_gcp_certificate_validated" in text
    assert "front_gcp" in text
    away = text.split("## Taking the Google Cloud front away")[1].split("\n## ")[0]
    assert "TF_VAR_front_gcp_enabled" in away
