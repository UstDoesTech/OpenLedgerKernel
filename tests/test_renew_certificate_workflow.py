"""I-06c: the workflow that renews the Azure front's certificate holds cloud access and a DNS token on a
public repository, so it is held to the rules of the other credentialed workflows and to two more: it
prints counts only, and it never uses the production authority unless told to. It also runs on a schedule,
which D-31 chose, so the rules for that are here. They read the workflow as data and do not run it."""
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / ".github" / "workflows" / "renew-certificate.yml"
REQUIREMENTS = ROOT / "scripts" / "renew-certificate-requirements.txt"

# Secrets, so the public log shows them masked: GitHub prints each step's env, and prints a variable in full.
SECRETS = {"PUBLIC_NAME", "ACME_EMAIL", "CLOUDFLARE_DNS_TOKEN", "AZURE_KEY_VAULT_NAME", "AZURE_KEY_VAULT_RESOURCE_GROUP",
           "AZURE_CLIENT_ID", "AZURE_TENANT_ID", "AZURE_SUBSCRIPTION_ID"}
# The only variables: a mode and the names of two vault objects, none of which identifies an account.
VARIABLES = {"CERTIFICATE_MODE", "CERTIFICATE_SECRET_NAME", "API_SECRET_NAME"}


def load():
    return yaml.safe_load(PATH.read_text())


def job():
    return load()["jobs"]["renew"]


def steps():
    return job()["steps"]


def code():
    return re.sub(r"(?m)^\s*#.*$", "", PATH.read_text())


def step(part):
    return next(s for s in steps() if part in s.get("name", ""))


def index(part):
    return steps().index(step(part))


def test_it_runs_on_a_schedule_or_when_the_owner_dispatches_it_and_from_nothing_else():
    triggers = load().get("on", load().get(True))
    assert set(triggers) == {"schedule", "workflow_dispatch"}
    assert len(triggers["schedule"]) == 1 and re.fullmatch(r"\d+ \d+ \* \* \d", triggers["schedule"][0]["cron"]), "once a week"
    for other in ("pull_request", "\npush:", "workflow_run", "issue_comment"):
        assert other not in code()
    cond = job()["if"]
    assert "github.ref == 'refs/heads/main'" in cond
    assert "github.event_name == 'schedule' || github.actor == github.repository_owner" in cond, "a dispatch is the owner's only"


def test_it_has_one_environment_one_job_and_the_least_permissions():
    assert list(load()["jobs"]) == ["renew"]
    assert job()["environment"] == "renew-certificate"
    assert load()["permissions"] == {"contents": "read"}
    assert job()["permissions"] == {"contents": "read", "id-token": "write"}
    assert load()["concurrency"] == {"group": "renew-certificate", "cancel-in-progress": False}


def test_every_action_is_pinned_to_a_commit_and_the_only_ones_are_checkout_and_azure_login():
    used = [s["uses"] for s in steps() if "uses" in s]
    assert all(re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", u) for u in used), used
    assert sorted(u.split("@")[0] for u in used) == ["actions/checkout", "azure/login"]
    checkout = next(s for s in steps() if "checkout" in s.get("uses", ""))
    assert checkout["with"] == {"persist-credentials": False}


def test_it_asks_the_production_authority_only_when_told_to_and_checks_by_default():
    mode = job()["env"]["MODE"]
    assert mode == "${{ inputs.mode || vars.CERTIFICATE_MODE || 'check' }}"
    inputs = (load().get("on", load().get(True)))["workflow_dispatch"]["inputs"]["mode"]
    assert inputs["default"] == "check" and inputs["options"] == ["check", "renew"]
    assert "production" not in code().lower().replace("production service", "")
    check = step("Check the settings")["run"]
    assert "(check|renew)" in check


def test_it_installs_pinned_tools_before_any_sign_in_and_checks_the_settings_first():
    assert index("Check the settings") < index("Install the certificate tools") < index("Azure (federated)")
    install = step("Install the certificate tools")["run"]
    assert "--require-hashes" in install and "--no-deps" in install and "scripts/renew-certificate-requirements.txt" in install
    assert "version_info[:2] == (3, 12)" in install, "the hashes are for Python 3.12"
    lines = [l for l in REQUIREMENTS.read_text().splitlines() if l and not l.startswith("#")]
    assert lines and all(re.fullmatch(r"[A-Za-z0-9_.-]+==[\w.]+( --hash=sha256:[0-9a-f]{64})+", l) for l in lines), "every line pinned by version and hash"
    names = {l.split("==")[0].lower() for l in lines}
    assert {"certbot", "certbot-dns-cloudflare"} <= names


def test_azure_signs_in_by_federation_and_nothing_else_is_signed_in():
    login = step("Azure (federated)")
    assert login["uses"].startswith("azure/login@")
    assert set(login["with"]) == {"client-id", "tenant-id", "subscription-id"}
    text = code()
    for needle in ("configure-aws-credentials", "google-github-actions/auth", "tofu", "AWS_", "GCP_", "client-secret", "AZURE_CLIENT_SECRET"):
        assert needle not in text, needle


def test_the_values_that_identify_the_estate_are_secrets_and_only_three_plain_variables_are_read():
    text = PATH.read_text()
    assert set(re.findall(r"secrets\.(\w+)", text)) == SECRETS
    assert set(re.findall(r"vars\.(\w+)", text)) == VARIABLES
    for name in SECRETS:
        assert "vars." + name not in text


def test_the_dns_token_is_the_dns_one_read_once_into_the_environment_and_never_on_a_command_line():
    text = code()
    assert text.count("secrets.CLOUDFLARE_DNS_TOKEN") == 1
    assert job()["env"]["CF_DNS_TOKEN"] == "${{ secrets.CLOUDFLARE_DNS_TOKEN }}"
    assert "CLOUDFLARE_API_TOKEN" not in text and "CF_API_TOKEN" not in text, "never the infra-apply token"
    for s in steps():
        run = s.get("run", "")
        assert "CF_DNS_TOKEN" not in run.replace('"${!name}"', "") or 'for name in' in run
        assert "echo" not in re.sub(r'echo "::error::[^"]*"|echo "ip=\$ip" >> "\$GITHUB_OUTPUT"|echo "\$RUNNER_TEMP/tools/bin" >> "\$GITHUB_PATH"', "", run)


def test_the_renewal_step_runs_the_script_alone_and_isolated():
    run = step("Renew")["run"]
    assert run.strip() == "python3 -I scripts/renew_certificate.py"
    assert "env" not in step("Renew"), "it reads the job's environment and adds nothing"


def test_the_vault_is_opened_for_this_run_only_and_closed_again_even_if_the_run_fails():
    opened, closed = step("Open the Azure Key Vault"), step("Close the Azure Key Vault")
    assert index("Open the Azure Key Vault") < index("Renew") < index("Close the Azure Key Vault")
    assert "network-rule add" in opened["run"] and "-o none" in opened["run"]
    assert "network-rule remove" in closed["run"] and "-o none" in closed["run"]
    assert "always()" in closed["if"] and "steps.keyvault.outputs.ip != ''" in closed["if"]
    assert "$ip/32" in opened["run"] and "/0" not in opened["run"].replace("/32", "")


def test_the_log_gets_counts_only():
    runs = "\n".join(s.get("run", "") for s in steps())
    assert "set -x" not in runs and "xtrace" not in runs
    assert "--debug" not in runs and "-v " not in runs
    assert "cat " not in runs and "printenv" not in runs and "env |" not in runs
    # Every az call drops its output, because the commands print what they touch.
    for line in re.findall(r"^\s*az keyvault .*$", runs, re.M):
        assert "-o none" in line, line


def test_the_environment_it_names_is_the_one_the_identity_trusts():
    layer = (ROOT / "infra" / "envs" / "uk" / "identities" / "main.tf").read_text()
    assert 'environment       = "renew-certificate"' in layer  # aligned with extra_vault_roles
    assert 'count  = var.certificate_renewal_enabled ? 1 : 0' in layer
    assert re.search(r'variable "certificate_renewal_enabled" \{[^}]*default\s+= false', (ROOT / "infra" / "envs" / "uk" / "identities" / "variables.tf").read_text(), re.S)
    out = (ROOT / "infra" / "envs" / "uk" / "identities" / "outputs.tf").read_text()
    block = out.split('output "renew_certificate_secrets"')[1]
    assert "AZURE_CLIENT_ID" in block and "AZURE_TENANT_ID" in block and "secret_value" not in block and "password" not in block


def test_the_runbook_and_the_credentials_guide_cover_it():
    runbook = (ROOT / "docs" / "runbooks" / "public-name.md").read_text()
    for needle in ("renew-certificate", "CERTIFICATE_MODE", "CLOUDFLARE_DNS_TOKEN", "CERTIFICATE_SECRET_NAME", "No required reviewers"):
        assert needle in runbook, needle
    guide = (ROOT / "docs" / "credentialed-workflows.md").read_text()
    assert "renew-certificate" in guide and "only exception" in guide


def test_only_the_renewal_identity_may_import_certificates_and_nothing_wider_is_listed():
    """S-16c: the extra role is given to the renewal identity alone, never added to the shared list."""
    root = Path(__file__).resolve().parent.parent
    shared = json.loads((root / "infra" / "rotation-identity.json").read_text())["azure"]["vault_roles"]
    assert "Key Vault Certificates Officer" not in shared
    for env in ("uk", "europe"):
        layer = (root / "infra" / "envs" / env / "identities" / "main.tf").read_text()
        renewal = layer.split('module "azure_renewal"')[1].split("\n}\n")[0]
        assert 'extra_vault_roles = ["Key Vault Certificates Officer"]' in renewal
        assert layer.count("extra_vault_roles") == 1, "the rotation identity does not get it"
    module = (root / "infra" / "modules" / "rotation-identity" / "azure" / "variables.tf").read_text()
    assert 'variable "extra_vault_roles"' in module and "default     = []" in module
    rights = json.loads((root / "infra" / "applier-rights.json").read_text())["azure"]["assignable_roles"]
    assert "Key Vault Certificates Officer" in rights


def test_the_script_imports_a_certificate_and_writes_a_secret_only_for_the_api_secret():
    """S-16d and S-16e: the certificate itself is imported, never set as a secret. The one secret the script
    writes is the Azure API secret, named by API_SECRET_NAME, to add the public pair to it."""
    text = (Path(__file__).resolve().parent.parent / "scripts" / "renew_certificate.py").read_text()
    assert '"certificate", "import"' in text
    sets = re.findall(r'"secret", "set".*?\n.*?\)', text, re.S)
    assert len(sets) == 1 and 'values["API_SECRET_NAME"]' in sets[0] and 'values["SECRET_NAME"]' not in sets[0]
