"""I-04 (D-30): one health-checked public name for the API, answered at Cloudflare.

These are checks of the files, because the provider cannot be run here. The first run on a real account is a
person's, and the runbook says what to look for."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
MODULE = ROOT / "infra" / "modules" / "public-name"
LAYER = ROOT / "infra" / "envs" / "uk" / "public-name"
SCRIPT = ROOT / "scripts" / "cloudflare_credential.py"


def tf(path: Path) -> str:
    return "\n".join(
        "\n".join(l for l in f.read_text().splitlines() if not l.lstrip().startswith("#"))
        for f in sorted(path.glob("*.tf"))
    )


def test_the_module_makes_one_health_check_one_pool_for_each_cell_and_one_dns_only_name():
    text = tf(MODULE)
    assert text.count('resource "cloudflare_load_balancer_monitor"') == 1
    assert text.count('resource "cloudflare_load_balancer_pool"') == 1 and "for_each = local.cells" in text
    assert text.count('resource "cloudflare_load_balancer" ') == 1
    # DNS only, so the client address stays visible to the allow-list and the sign-in limits.
    assert re.search(r"proxied\s*=\s*false", text)
    assert "proxied = true" not in text
    # The check asks the cells' own health path, which says nothing about a tenant.
    assert re.search(r"path\s*=\s*var\.health_path", text) and re.search(r'default\s*=\s*"/healthz"', text)
    assert re.search(r'expected_codes\s*=\s*"200"', text)
    assert re.search(r"allow_insecure\s*=\s*false", text)


def test_it_makes_nothing_without_a_name_and_says_so_with_a_precondition_when_it_is_asked_to():
    text = tf(MODULE)
    assert "on    = var.enabled ? 1 : 0" in text or re.search(r"on\s*=\s*var\.enabled \? 1 : 0", text)
    assert re.search(r"cells\s*=\s*var\.enabled \? var\.targets : \{\}", text)
    assert "precondition" in text and "at least one cell with a public address" in text
    layer = tf(LAYER)
    assert re.search(r'enabled\s*=\s*var\.public_name != ""', layer)


def test_the_time_to_live_the_interval_and_the_policy_have_limits_and_safe_defaults():
    text = tf(MODULE)
    for name, low, high, default in (("ttl", 30, 600, 60), ("interval", 15, 600, 60), ("timeout", 1, 30, 5), ("retries", 0, 5, 2)):
        block = text.split(f'variable "{name}"', 1)[1].split("\nvariable ", 1)[0]
        assert re.search(rf"default\s*=\s*{default}\b", block), name
        assert f">= {low}" in block and f"<= {high}" in block, name
    assert 'contains(["off", "random", "dynamic_latency"], var.steering_policy)' in text


def test_the_layer_reads_the_aws_front_from_the_api_layer_and_takes_any_other_address_by_hand():
    text = tf(LAYER)
    assert 'key    = "${local.geo}/api"' in text
    assert 'local.front.load_balancer_dns_name' in text and "var.additional_targets" in text
    # Nothing in the outputs shows an address or a credential.
    outputs = (LAYER / "outputs.tf").read_text()
    assert "load_balancer_dns_name" not in outputs and "address" not in outputs.lower().replace("no address is shown", "")
    assert not re.search(r"(?i)token|secret", outputs)


def test_the_layer_has_no_credential_variable_and_the_provider_reads_it_from_the_environment():
    text = tf(LAYER)
    assert 'provider "cloudflare" {}' in text
    assert not re.search(r'variable\s+"[^"]*(token|secret|api_key)[^"]*"', text, re.I)
    assert "api_token" not in text and "CLOUDFLARE_API_TOKEN" not in text


def test_the_provider_is_pinned_once_and_every_use_matches():
    pins = json.loads((ROOT / "infra" / "providers.json").read_text())
    assert pins["cloudflare"] == {"source": "cloudflare/cloudflare", "version": "~> 5.8"}
    for path in (MODULE / "versions.tf", LAYER / "versions.tf"):
        assert 'source  = "cloudflare/cloudflare"' in path.read_text() and 'version = "~> 5.8"' in path.read_text()


def run(layer, env):
    full = {k: v for k, v in os.environ.items() if k not in ("CF_API_TOKEN", "CLOUDFLARE_API_TOKEN")}
    full.update(env)
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), layer, "--", sys.executable, "-c",
         "import os; print(os.environ.get('CLOUDFLARE_API_TOKEN', 'none')); print(os.environ.get('CF_API_TOKEN', 'none'))"],
        capture_output=True, text=True, env=full,
    )


def test_only_the_public_name_layer_gets_the_token_and_under_the_providers_own_name_only():
    got = run("public-name", {"CF_API_TOKEN": "abc123"})
    assert got.returncode == 0 and got.stdout.split() == ["abc123", "none"]
    for layer in ("network", "api", "lakebase-access-aws", "public-name-extra", "workspace-aws"):
        got = run(layer, {"CF_API_TOKEN": "abc123"})
        assert got.returncode == 0 and got.stdout.split() == ["none", "none"], layer


def test_without_the_secret_the_layer_gets_nothing_and_an_odd_value_stops_the_run_without_printing_it():
    assert run("public-name", {}).stdout.split() == ["none", "none"]
    bad = run("public-name", {"CF_API_TOKEN": "secret-part another-part"})
    assert bad.returncode == 1 and "secret-part" not in bad.stdout + bad.stderr
    assert run("public-name", {"CF_API_TOKEN": "line\nbreak"}).returncode == 1


def test_a_bad_call_to_the_script_is_refused():
    got = subprocess.run([sys.executable, "-I", str(SCRIPT), "public-name", "x"], capture_output=True, text=True)
    assert got.returncode == 2


def workflow_text(name):
    return (ROOT / ".github" / "workflows" / name).read_text()


@pytest.mark.parametrize("name", ["infra-apply.yml", "infra-environment.yml"])
def test_the_token_is_named_only_where_tofu_runs_through_the_script(name):
    text = workflow_text(name)
    wf = yaml.safe_load(text)
    holders = [
        step["name"]
        for job in wf["jobs"].values()
        for step in job["steps"]
        if "CLOUDFLARE_API_TOKEN" in yaml.safe_dump(step)
    ]
    assert holders, name
    for job in wf["jobs"].values():
        for step in job["steps"]:
            if "CLOUDFLARE_API_TOKEN" in yaml.safe_dump(step):
                assert set(step["env"]) >= {"CF_API_TOKEN"} and "tofu" in step["run"]
                calls = [l for l in step["run"].splitlines() if re.search(r"\btofu\b.* (plan|apply)\b", l) and "show" not in l]
                assert calls
                for line in calls:
                    assert "cloudflare_credential.py" in line, line
            else:
                assert "CF_API_TOKEN" not in yaml.safe_dump(step), step.get("name")
    # No other workflow holds it.
    # The one other workflow that holds a Cloudflare token is renew-certificate (I-06c, D-31). It holds a
    # different one, a token that may only edit DNS records, and never this one (its own tests check that).
    for other in (ROOT / ".github" / "workflows").glob("*.yml"):
        if other.name not in ("infra-apply.yml", "infra-environment.yml"):
            body = other.read_text()
            assert "CLOUDFLARE_API_TOKEN" not in body and "CF_API_TOKEN" not in body, other.name
            if other.name != "renew-certificate.yml":
                assert "CLOUDFLARE" not in body, other.name


def test_the_layer_is_in_the_lifecycle_after_the_api_layer_it_reads():
    layers = json.loads((ROOT / "infra" / "envs" / "uk" / "lifecycle.json").read_text())["layers"]
    assert layers.index("public-name") > layers.index("api")


def test_the_documents_say_how_to_set_it_up_and_take_it_away():
    runbook = (ROOT / "docs" / "runbooks" / "public-name.md").read_text()
    for needle in ("DNS only", "TF_VAR_public_name", "CLOUDFLARE_API_TOKEN", "Taking the name away", "Nothing here has been run against a real Cloudflare account"):
        assert needle in runbook, needle
    assert "the business" not in runbook.lower() and "—" not in runbook and "–" not in runbook
    text = (ROOT / "docs" / "credentialed-workflows.md").read_text()
    section = text.split("## The Cloudflare token (I-04)", 1)[1].split("\n## ", 1)[0]
    assert "Only that layer gets a Cloudflare credential" in section
    assert "never a variable" in section and "Rotate it" in section
