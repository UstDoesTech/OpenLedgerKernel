"""The Databricks account-level credential reaches only the workspace layers, only in infra-apply (S-08) and
the two steps of infra-environment that work through the layers (S-09)."""
import json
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
ENVIRONMENT = yaml.safe_load((WORKFLOWS / "infra-environment.yml").read_text())
SECRETS = [f"DATABRICKS_{c}_{n}" for c in ("AWS", "AZURE") for n in ("HOST", "CLIENT_ID", "OAUTH_SECRET")]
SENTINELS = ["https://accounts.example.invalid", "client-id-sentinel", "client-secret-sentinel"]


PROBE = "import json, os; print(json.dumps({k: v for k, v in os.environ.items() if k.startswith(('DATABRICKS_', 'DBX_'))}))"


def run(layer, **env):
    """Run the probe through the script, as the workflow runs tofu. Returns the process and what the probe saw."""
    full = {"PATH": os.environ["PATH"], **env}
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), layer, "--", sys.executable, "-c", PROBE], env=full, capture_output=True, text=True)
    seen = json.loads(r.stdout) if r.returncode == 0 else None
    return r, seen


def aws(**more):
    return {"DBX_AWS_HOST": SENTINELS[0], "DBX_AWS_CLIENT_ID": SENTINELS[1], **more}


def test_a_workspace_layer_gets_the_credential_of_its_cloud_and_no_other():
    r, seen = run("workspace-aws", **aws(DBX_AWS_OAUTH_SECRET=SENTINELS[2], DBX_AZURE_CLIENT_ID="other-cloud"))
    assert seen == {
        "DATABRICKS_HOST": SENTINELS[0],
        "DATABRICKS_CLIENT_ID": SENTINELS[1],
        "DATABRICKS_CLIENT_SECRET": SENTINELS[2],
    }


def test_without_a_secret_the_run_signs_in_by_federation():
    r, seen = run("workspace-azure", DBX_AZURE_HOST="https://a", DBX_AZURE_CLIENT_ID="c")
    assert seen == {"DATABRICKS_HOST": "https://a", "DATABRICKS_CLIENT_ID": "c", "DATABRICKS_AUTH_TYPE": "github-oidc"}


@pytest.mark.parametrize(
    "layer",
    ["network", "cells", "api", "identities", "workspace", "workspace-gcp", "workspace-aws2", "lakebase", "lakebase-gcp", "lakebase-access", "lakebase-access-gcp", "lakebase-aws2", "access-aws", "my-lakebase-aws", "lakebase-access-aws-2", "databricks-aws"],
)
def test_every_other_layer_gets_nothing_even_when_the_secrets_exist(layer):
    r, seen = run(layer, **aws(DBX_AWS_OAUTH_SECRET=SENTINELS[2]))
    assert r.returncode == 0 and seen == {}


@pytest.mark.parametrize("layer", ["workspace", "lakebase", "lakebase-access"])
@pytest.mark.parametrize("cloud", ["aws", "azure"])
def test_the_workspace_lakebase_and_access_layers_of_a_cloud_get_that_clouds_credential_and_no_other(layer, cloud):
    mine = {f"DBX_{cloud.upper()}_HOST": "https://mine", f"DBX_{cloud.upper()}_CLIENT_ID": "mine-id", f"DBX_{cloud.upper()}_OAUTH_SECRET": "mine-secret"}
    other_cloud = "AZURE" if cloud == "aws" else "AWS"
    other = {f"DBX_{other_cloud}_HOST": "https://other", f"DBX_{other_cloud}_CLIENT_ID": "other-id"}
    r, seen = run(f"{layer}-{cloud}", **mine, **other)
    assert seen == {"DATABRICKS_HOST": "https://mine", "DATABRICKS_CLIENT_ID": "mine-id", "DATABRICKS_CLIENT_SECRET": "mine-secret"}


@pytest.mark.parametrize("layer", ["workspace-aws", "lakebase-aws", "lakebase-access-aws"])
def test_a_layer_gets_nothing_and_does_not_fail_when_none_of_its_clouds_secrets_are_set(layer):
    """An environment with no Lakebase cell in a cloud has no Databricks account there. The layer makes nothing."""
    r, seen = run(layer, DBX_AZURE_HOST="https://other", DBX_AZURE_CLIENT_ID="other-id")
    assert r.returncode == 0 and seen == {}


def test_a_client_secret_alone_is_still_an_error():
    r, seen = run("workspace-aws", DBX_AWS_OAUTH_SECRET="s")
    assert r.returncode == 1 and seen is None


def test_the_script_itself_prints_nothing_and_replaces_itself_with_the_command():
    r, _ = run("workspace-aws", **aws(DBX_AWS_OAUTH_SECRET=SENTINELS[2]))
    assert r.stderr == ""
    assert "print(" not in SCRIPT.read_text().split("def main")[0].split("def environment")[1]
    code = SCRIPT.read_text()
    assert "GITHUB_ENV" not in code and "open(" not in code, "the credential is never written to a file"
    assert "os.execvpe" in code


@pytest.mark.parametrize(
    "env",
    [
        {"DBX_AWS_CLIENT_ID": "x"},  # no host
        {"DBX_AWS_HOST": "https://h"},  # no client id
        {"DBX_AWS_HOST": "http://h", "DBX_AWS_CLIENT_ID": "x"},  # not https
        {"DBX_AWS_HOST": "https://h\nINJECT=1", "DBX_AWS_CLIENT_ID": "x"},  # a line break
    ],
)
def test_a_missing_or_odd_value_fails_before_the_command_runs(env):
    r, seen = run("workspace-aws", **env)
    assert r.returncode == 1 and seen is None
    assert "INJECT" not in r.stdout + r.stderr and "https://h" not in r.stdout + r.stderr


def test_a_bad_call_is_refused():
    r = subprocess.run([sys.executable, "-I", str(SCRIPT), "workspace-aws"], capture_output=True, text=True)
    assert r.returncode == 2


def jobs():
    return APPLY["jobs"].items()


WRAPPED = ("Plan", "Plan again and check it is the plan that was shown", "Apply the saved plan")


def test_only_the_plan_and_apply_steps_get_the_secrets_and_each_runs_tofu_through_the_script():
    seen = set()
    for name, job in jobs():
        for step in job["steps"]:
            used = set(re.findall(r"secrets\.(DATABRICKS_[A-Z_]+)", yaml.safe_dump(step)))
            if not used:
                continue
            seen.add(step["name"])
            assert used == set(SECRETS), step["name"]
            # The Cloudflare token (I-04) is the one other credential these steps hold, and it too goes through a script.
            assert set(step["env"]) == {f"DBX_{c}_{n}" for c in ("AWS", "AZURE") for n in ("HOST", "CLIENT_ID", "OAUTH_SECRET")} | {"CF_API_TOKEN"}
            tofu = [l for l in step["run"].splitlines() if re.search(r"\btofu\b.* (plan|apply) ", l) and "show" not in l]
            assert tofu and all('databricks_credential.py "$INPUT_LAYER" -- tofu' in l and 'cloudflare_credential.py "$INPUT_LAYER" -- python3 -I scripts/databricks_credential.py' in l and l.strip().startswith("scripts/quiet.sh ") for l in tofu), step["name"]
    assert seen == set(WRAPPED)


LOOPS = {"Work through the environment", "Work through the environment in reverse"}
SIX = {f"DBX_{c}_{n}" for c in ("AWS", "AZURE") for n in ("HOST", "CLIENT_ID", "OAUTH_SECRET")}


def loop_steps():
    return [(name, step) for name, job in ENVIRONMENT["jobs"].items() for step in job["steps"] if step.get("name") in LOOPS]


def test_infra_environment_gives_the_six_secrets_to_its_up_and_down_loops_and_no_other_step():
    found = loop_steps()
    assert sorted((job, step["name"]) for job, step in found) == [("down", "Work through the environment in reverse"), ("up", "Work through the environment")]
    for _, step in found:
        assert set(step["env"]) == SIX | {"CF_API_TOKEN"}
        assert set(re.findall(r"secrets\.(DATABRICKS_[A-Z_]+)", yaml.safe_dump(step))) == set(SECRETS)


def test_every_plan_apply_and_destroy_in_the_loops_goes_through_the_script_with_the_layer_name():
    for _, step in loop_steps():
        calls = [l for l in step["run"].splitlines() if re.search(r"\btofu\b.* (plan|apply)\b", l) and "show" not in l]
        assert len(calls) >= 2, "the loop must plan and apply"
        for line in calls:
            assert line.strip().startswith("scripts/quiet.sh ") and 'python3 -I scripts/databricks_credential.py "$name" -- tofu' in line, line
            assert 'python3 -I scripts/cloudflare_credential.py "$name" -- python3 -I scripts/databricks_credential.py' in line, line
        # Initialise and show do not configure a provider, so they run without the credential.
        for line in step["run"].splitlines():
            if re.search(r"\btofu\b.* init ", line):
                assert "databricks_credential" not in line


def test_no_infra_environment_job_runs_a_layer_without_naming_it_to_the_script():
    for _, step in loop_steps():
        assert "$INPUT_LAYER" not in step["run"]
        assert re.search(r'databricks_credential\.py "\$name"', step["run"])


def test_the_environment_lifecycle_lists_both_workspace_layers_in_order():
    layers = json.loads((ROOT / "infra" / "envs" / "uk" / "lifecycle.json").read_text())["layers"]
    assert layers.index("private-access") < layers.index("workspace-aws") < layers.index("cells")
    assert layers.index("network") < layers.index("workspace-azure") < layers.index("cells")


def test_the_credential_is_in_no_other_step_job_or_workflow():
    for path in WORKFLOWS.glob("*.yml"):
        doc = yaml.safe_load(path.read_text())
        for name, job in doc["jobs"].items():
            for step in job["steps"]:
                text = yaml.safe_dump({k: v for k, v in step.items() if k != "name"})
                if path.name == "infra-apply.yml" and step.get("name") in WRAPPED:
                    continue
                if path.name == "infra-environment.yml" and step.get("name") in LOOPS:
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
                    # Decision D-28: the fallback's client secret goes from the Databricks resource into the
                    # cell's own secret store, in these two modules, in these two lines and nowhere else.
                    if f.name == "main.tf" and "databricks-principals" in f.parts and re.fullmatch(
                        r"\s*client_secret\s*=\s*databricks_service_principal_secret\.fallback\[0\]\.secret\s*", line
                    ):
                        continue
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
