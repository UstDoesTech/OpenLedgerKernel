"""The Databricks account-level credential reaches only the workspace layers, only in infra-apply (S-08)."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "databricks_credential.py"
WORKFLOWS = ROOT / ".github" / "workflows"
APPLY = yaml.safe_load((WORKFLOWS / "infra-apply.yml").read_text())
STEP = "Give the Databricks provider its credential"
SECRETS = [f"DATABRICKS_{c}_{n}" for c in ("AWS", "AZURE") for n in ("HOST", "CLIENT_ID", "OAUTH_SECRET")]
SENTINELS = ["https://accounts.example.invalid", "client-id-sentinel", "client-secret-sentinel"]


def run(layer, tmp_path, **env):
    gh = tmp_path / "github_env"
    gh.write_text("")
    full = {"PATH": os.environ["PATH"], "GITHUB_ENV": str(gh), **env}
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), layer], env=full, capture_output=True, text=True)
    return r, gh.read_text()


def aws(**more):
    return {"DBX_AWS_HOST": SENTINELS[0], "DBX_AWS_CLIENT_ID": SENTINELS[1], **more}


def test_a_workspace_layer_gets_the_credential_of_its_cloud(tmp_path):
    r, written = run("workspace-aws", tmp_path, **aws(DBX_AWS_OAUTH_SECRET=SENTINELS[2], DBX_AZURE_CLIENT_ID="other-cloud"))
    assert r.returncode == 0
    for name in ("DATABRICKS_HOST", "DATABRICKS_CLIENT_ID", "DATABRICKS_CLIENT_SECRET"):
        assert name in written
    assert "other-cloud" not in written and "AUTH_TYPE" not in written


def test_without_a_secret_the_run_signs_in_by_federation(tmp_path):
    r, written = run("workspace-aws", tmp_path, **aws())
    assert r.returncode == 0
    assert "DATABRICKS_AUTH_TYPE" in written and "github-oidc" in written
    assert "DATABRICKS_CLIENT_SECRET" not in written


@pytest.mark.parametrize("layer", ["network", "cells", "api", "identities", "workspace", "workspace-gcp", "workspace-aws2"])
def test_every_other_layer_gets_nothing_even_when_the_secrets_exist(layer, tmp_path):
    r, written = run(layer, tmp_path, **aws(DBX_AWS_OAUTH_SECRET=SENTINELS[2]))
    assert r.returncode == 0 and written == ""


def test_the_log_never_holds_a_value_except_in_a_mask_command(tmp_path):
    r, _ = run("workspace-aws", tmp_path, **aws(DBX_AWS_OAUTH_SECRET=SENTINELS[2]))
    shown = [l for l in (r.stdout + r.stderr).splitlines() if not l.startswith("::add-mask::")]
    assert not any(v in l for l in shown for v in SENTINELS)
    masked = {l[len("::add-mask::"):] for l in r.stdout.splitlines() if l.startswith("::add-mask::")}
    assert masked == set(SENTINELS)


@pytest.mark.parametrize(
    "env",
    [
        {"DBX_AWS_CLIENT_ID": "x"},  # no host
        {"DBX_AWS_HOST": "https://h"},  # no client id
        {"DBX_AWS_HOST": "http://h", "DBX_AWS_CLIENT_ID": "x"},  # not https
        {"DBX_AWS_HOST": "https://h\nINJECT=1", "DBX_AWS_CLIENT_ID": "x"},  # a line break
    ],
)
def test_a_missing_or_odd_value_fails_without_writing_anything(env, tmp_path):
    r, written = run("workspace-aws", tmp_path, **env)
    assert r.returncode == 1 and written == ""
    assert "INJECT" not in r.stdout + r.stderr


def jobs():
    return APPLY["jobs"].items()


def test_both_jobs_run_the_step_before_tofu_initialises_and_name_every_secret_once():
    for name, job in jobs():
        steps = job["steps"]
        names = [s.get("name") for s in steps]
        assert STEP in names, name
        assert names.index(STEP) < names.index("Initialise")
        step = steps[names.index(STEP)]
        assert re.search(r"databricks_credential\.py", step["run"])
        used = {m for m in re.findall(r"secrets\.(DATABRICKS_[A-Z_]+)", yaml.safe_dump(step))}
        assert used == set(SECRETS)


def test_the_credential_is_in_no_other_step_job_or_workflow():
    for path in WORKFLOWS.glob("*.yml"):
        doc = yaml.safe_load(path.read_text())
        for name, job in doc["jobs"].items():
            for step in job["steps"]:
                text = yaml.safe_dump({k: v for k, v in step.items() if k != "name"})
                if path.name == "infra-apply.yml" and step.get("name") == STEP:
                    continue
                assert "DATABRICKS_" not in text and "DBX_" not in text, f"{path.name}/{name}/{step.get('name')}"
            assert "DATABRICKS_" not in yaml.safe_dump(job.get("env", {}))
        assert "DATABRICKS_" not in yaml.safe_dump(doc.get("env", {}))


def test_the_credential_is_never_a_variable_or_a_value_in_any_layer_or_module():
    pattern = re.compile(r"client_secret|DATABRICKS_(TOKEN|CLIENT)|\bdapi[0-9a-f]{8,}|dose[0-9a-f]{8,}", re.I)
    for f in (ROOT / "infra").rglob("*"):
        if f.is_file() and f.suffix in {".tf", ".tfvars", ".json"} and ".terraform" not in f.parts:
            for line in f.read_text().splitlines():
                if pattern.search(line):
                    # An input that holds a secret, named for what it is, is only allowed as an OpenTofu
                    # sensitive variable with no default; a Databricks credential is neither.
                    assert re.search(r"azure|aws_secret|github", line, re.I), f"{f.relative_to(ROOT)}: {line.strip()[:60]}"


def test_infra_apply_still_runs_only_by_dispatch_from_main():
    on = APPLY.get("on") or APPLY.get(True)
    assert set(on) == {"workflow_dispatch"}
    text = (WORKFLOWS / "infra-apply.yml").read_text()
    assert "pull_request" not in text and "ref != 'refs/heads/main'" in text.replace('"', "'") or "refs/heads/main" in text


def test_the_credentialed_workflows_document_says_what_the_credential_may_do_and_how_to_rotate_it():
    doc = (ROOT / "docs" / "credentialed-workflows.md").read_text()
    for secret in SECRETS:
        assert secret in doc, secret
    assert re.search(r"## .*Databricks", doc)
    section = doc[doc.index("Databricks account-level credential"):]
    assert "rotate" in section.lower() and "workspace-aws" in section and "workspace-azure" in section
