"""S-12: where each cloud front stands on hybrid post-quantum key exchange (D-34), checked without a cloud account.

The AWS front must use a policy that offers it. The Google and Azure fronts cannot set it from this code yet, so
each says so in a comment with the date checked, and docs/design.md lists all three. A person applies any change."""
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


def test_the_google_front_says_why_it_does_not_set_the_option_and_which_task_will():
    text = raw("api-front-gcp")
    assert "Checked 2026-12-09" in text and "S-15" in text
    assert "post_quantum_key_exchange" in text
    # Not set in code: the pinned provider (~> 6.0) has no such argument, so setting it would fail validation.
    code = re.sub(r"(?m)^\s*#.*$", "", text)
    assert "post_quantum_key_exchange" not in code
    assert '"~> 6.0"' in (MODULES / "api-front-gcp" / "versions.tf").read_text()


def test_the_azure_front_says_it_is_not_post_quantum_with_the_date_checked():
    text = raw("api-front-azure")
    assert "NOT post-quantum" in text and "Checked 2026-12-09" in text


def test_the_design_lists_every_front_and_whether_it_is_protected():
    section = DESIGN.split("### Encryption in transit, and post-quantum key exchange", 1)[1].split("\n### ", 1)[0]
    rows = {m.group(1): m.group(2) for m in re.finditer(r"(?m)^\s*\| (AWS|Google|Azure)[^|]*\| ([^|]+) \|", section)}
    assert set(rows) == {"AWS", "Google", "Azure"}
    assert rows["AWS"].startswith("Yes") and rows["Google"].startswith("Yes") and rows["Azure"].strip() == "No"
    assert "Checked 2026-12-09" in section
