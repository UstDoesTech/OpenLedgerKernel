"""S-12: where each cloud front stands on hybrid post-quantum key exchange (D-34), checked without a cloud account.

The AWS front must use a policy that offers it. The Google and Azure fronts cannot set it from this code yet, so
each says so in a comment with the date checked, and docs/design.md lists all three. A person applies any change."""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULES = ROOT / "infra" / "modules"
DESIGN = (ROOT / "docs" / "design.md").read_text()


def raw(name):
    return (MODULES / name / "main.tf").read_text()


def test_the_aws_front_uses_a_post_quantum_policy_that_keeps_tls_1_2_as_the_floor():
    policies = re.findall(r'ssl_policy\s*=\s*"([^"]+)"', raw("api-front-aws"))
    assert policies == ["ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09"]
    assert "-PQ-" in policies[0] and "TLS13-1-2" in policies[0]


def test_the_google_front_states_post_quantum_key_exchange_and_the_provider_has_the_argument():
    code = re.sub(r"(?m)^\s*#.*$", "", raw("api-front-gcp"))
    policy = re.search(r'resource "google_compute_ssl_policy" "this" \{.*?\n\}', code, re.S).group(0)
    assert 'post_quantum_key_exchange = "ENABLED"' in policy
    assert 'min_tls_version           = "TLS_1_2"' in policy
    # The argument exists from google provider 7.34, so the module and the shared pin must not allow 6.x.
    module = (MODULES / "api-front-gcp" / "versions.tf").read_text()
    shared = json.loads((ROOT / "infra" / "providers.json").read_text())["google"]["version"]
    assert shared == "~> 7.34" and '"~> 7.34"' in module


def test_the_old_azure_gateway_says_it_is_not_post_quantum_with_the_date_checked():
    # Kept only until the name has moved to Front Door (S-16b).
    text = raw("api-front-azure")
    assert "NOT post-quantum" in text and "Checked 2026-12-09" in text


def test_the_azure_front_door_offers_the_hybrid_group_first():
    text = raw("api-front-azure-door")
    assert 'key_exchange_groups = ["X25519MLKEM768", "SecP256r1MLKEM768", "prime256v1", "secp384r1"]' in text
    assert 'serverTlsGroupPolicy = "Custom"' in text


def test_the_design_lists_every_front_and_whether_it_is_protected():
    section = DESIGN.split("### Encryption in transit, and post-quantum key exchange", 1)[1].split("\n### ", 1)[0]
    rows = {m.group(1): m.group(2) for m in re.finditer(r"(?m)^\s*\| (AWS|Google|Azure)[^|]*\| ([^|]+) \|", section)}
    assert set(rows) == {"AWS", "Google", "Azure"}
    assert rows["AWS"].startswith("Yes") and rows["Google"].startswith("Yes") and rows["Azure"].strip() == "Yes"
    assert "by Google's default" not in section, "Google's setting is stated in code now (S-15)"
    assert "Checked 2026-12-09" in section
