"""K-24bs: the workflow that carries a Lakebase project's administrator credentials from GitHub secrets into
the cell's cloud secret holds cloud access on a public repository, so these tests hold it to the rules of the
other credentialed workflows and to one more: it only writes. They read the workflow as data and run the
builder script on made-up values. They do not run the workflow."""
import json
import os
import re
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / ".github" / "workflows" / "lakebase-administrator.yml"
SCRIPT = ROOT / "scripts" / "lakebase_administrator_files.py"
DOC = (ROOT / "docs" / "credentialed-workflows.md").read_text()
RUNBOOK = (ROOT / "docs" / "runbooks" / "applying-the-ledger-schema.md").read_text()

CREDENTIALS = {
    "LAKEBASE_ADMIN_WORKSPACE", "LAKEBASE_ADMIN_CLIENT_ID", "LAKEBASE_ADMIN_CLIENT_SECRET",
    "LAKEBASE_ADMIN_FEDERATION_IDENTITY", "LAKEBASE_ADMIN_FEDERATION_AUDIENCE", "LAKEBASE_ADMIN_ENDPOINT",
    "LAKEBASE_ADMIN_CONN",
}
SECRET_NAMES = {"LAKEBASE_ADMIN_AWS_SECRET", "LAKEBASE_ADMIN_AZURE_SECRET"}
KNOWN = CREDENTIALS | SECRET_NAMES | {
    "PLAN_STORE", "AWS_ROLE_ARN", "AZURE_CLIENT_ID", "AZURE_TENANT_ID", "AZURE_SUBSCRIPTION_ID",
    "AZURE_KEY_VAULT_NAME", "AZURE_KEY_VAULT_RESOURCE_GROUP",
}


def load():
    return yaml.safe_load(PATH.read_text())


def job():
    return load()["jobs"]["carry"]


def steps():
    return job()["steps"]


def step(part):
    return next(s for s in steps() if part in s.get("name", ""))


def code():
    return re.sub(r"(?m)^\s*#.*$", "", PATH.read_text())


# ---- the guards every credentialed workflow has -------------------------------------------------------------


def test_only_a_person_dispatching_it_starts_a_run_and_nothing_schedules_it():
    triggers = load().get("on", load().get(True))
    assert set(triggers) == {"workflow_dispatch"}
    for word in ("schedule", "pull_request", "\npush:", "workflow_run", "repository_dispatch"):
        assert word not in code(), word


def test_it_runs_only_from_main_by_the_owner_and_waits_for_the_approval_of_the_shared_environment():
    assert "github.ref == 'refs/heads/main'" in job()["if"]
    assert "github.actor == github.repository_owner" in job()["if"]
    assert job()["environment"] == "rotate-credentials"


def test_one_run_at_a_time_and_none_is_cancelled_part_way():
    c = load()["concurrency"]
    assert c["group"] == "lakebase-administrator" and c["cancel-in-progress"] is False


def test_permissions_are_the_least_that_works():
    assert load()["permissions"] == {"contents": "read"}
    assert job()["permissions"] == {"contents": "read", "id-token": "write"}


def test_third_party_actions_are_pinned_to_a_commit():
    for s in steps():
        if "uses" in s:
            assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", s["uses"]), s["uses"]


def test_the_input_is_checked_before_use_and_never_put_in_a_script_directly():
    assert "${{ inputs." not in re.sub(r"(?m)^\s*(INPUT_\w+|group):.*$", "", code()).replace("inputs.cloud == 'azure'", "")
    check = step("Check the inputs")["run"]
    assert "INPUT_CLOUD" in check and "(aws|azure)" in check
    assert load()[True]["workflow_dispatch"]["inputs"]["cloud"]["options"] == ["aws", "azure"]


def test_no_cloud_secret_is_stored_and_only_the_known_secrets_are_read():
    used = set(re.findall(r"secrets\.(\w+)", code()))
    assert used <= KNOWN, used - KNOWN
    assert "secrets.GITHUB_TOKEN" not in code()
    assert not re.search(r"AKIA|-----BEGIN|access_key", code())


def test_values_that_identify_the_estate_are_secrets_never_variables():
    assert set(re.findall(r"vars\.(\w+)", code())) <= {"AWS_REGION"}


def test_it_applies_nothing_and_names_no_other_credential_or_command_of_the_other_workflows():
    for word in ("tofu", "terraform", "managed-role", "DATABRICKS_", "DBX_", "ledger-pki", "cargo"):
        assert word not in code(), word


# ---- the credentials reach one step and no action --------------------------------------------------------------


def test_the_credentials_are_in_the_builder_steps_environment_and_in_no_other_and_never_the_jobs():
    assert not set(job()["env"]) & (CREDENTIALS | SECRET_NAMES)
    for name in CREDENTIALS:
        holders = [s["name"] for s in steps() if name in s.get("env", {})]
        assert holders == ["Build the two files from the environment's secrets"], (name, holders)
    for name in SECRET_NAMES:
        for s in steps():
            if name in s.get("env", {}):
                assert "uses" not in s, f"{name} is given to an action"
    for s in steps():
        if "uses" in s:
            assert not (set(s.get("env", {})) & (CREDENTIALS | SECRET_NAMES)), s["uses"]


def test_the_files_are_built_before_any_cloud_sign_in_by_the_reviewed_script_on_main():
    names = [s.get("name", "") + s.get("uses", "") for s in steps()]
    build = next(i for i, n in enumerate(names) if "Build the two files" in n)
    first_login = min(i for i, n in enumerate(names) if re.search(r"configure-aws-credentials|azure/login", n))
    assert build < first_login
    assert "scripts/lakebase_administrator_files.py" in step("Build the two files")["run"]
    assert step("Check the inputs")["name"] == steps()[1]["name"]


def test_it_only_writes_the_secret_and_never_reads_lists_or_removes_one():
    for forbidden in ("get-secret-value", "describe-secret", "list-secrets", "delete-secret", "secret show",
                      "secret list", "secret download", "secret delete", "secret backup", "get-secret"):
        assert forbidden not in code(), forbidden
    write = step("Write the secret")["run"]
    assert "put-secret-value" in write and "secret set" in write
    for line in write.splitlines():
        if "put-secret-value" in line or "secret set" in line:
            assert "scripts/quiet.sh" in line, line
    assert "--output none" in write and "-o none" in write


def test_nothing_is_printed_but_fixed_phrases_and_the_cloud_tools_output_goes_to_a_log_file():
    for s in steps():
        text = re.sub(r'\{\n.*?\n\s*\} >> "\$GITHUB_STEP_SUMMARY"', "", s.get("run", ""), flags=re.S)
        for line in text.splitlines():
            line = line.strip()
            if re.match(r"(echo|printf|cat)\b", line) and not re.search(r">>?\s*\"?\$|> *\"", line):
                assert line.startswith(('echo "::error::', 'echo "::warning::', 'echo "Wrote one new version')) or re.match(r"echo\s*$", line), line
    for forbidden in ("set -x", "set -o xtrace", "--debug", "--verbose", 'cat "$RUNNER_TEMP', "jq "):
        assert forbidden not in code(), forbidden
    assert "scripts/quiet.sh write-aws aws secretsmanager" in code() and "scripts/quiet.sh write-azure az keyvault" in code()


def test_the_summary_holds_a_fixed_sentence_the_cloud_name_and_the_run_id_only():
    write = step("Write the secret")["run"]
    summary = write[write.index("GITHUB_STEP_SUMMARY") - 260 : write.index("GITHUB_STEP_SUMMARY") + 30]
    assert "INPUT_CLOUD" in summary and "GITHUB_RUN_ID" in summary and "2 entries" in summary
    for forbidden in ("LAKEBASE", "VAULT", "SECRET", "workspace", "endpoint"):
        assert forbidden not in summary.replace("GITHUB_STEP_SUMMARY", ""), forbidden


def test_what_the_run_kept_on_the_runner_is_removed_even_after_a_failure_and_logs_are_kept_before_the_vault_closes():
    removed = step("Remove what the run kept")
    assert removed["if"] == "always()" and "administrator.json" in removed["run"]
    names = [s.get("name", "") for s in steps()]
    assert names.index("Keep the logs in the plan store") < names.index("Close the Azure Key Vault again")
    assert step("Keep the logs")["if"] == "always()"
    assert "upload-artifact" not in code() and "actions/cache" not in code()


def test_the_key_vault_is_opened_for_the_run_only_and_closed_again_even_after_a_failure():
    opened, closed = step("Open the Azure Key Vault"), step("Close the Azure Key Vault")
    assert "network-rule add" in opened["run"] and "-o none" in opened["run"]
    assert "network-rule remove" in closed["run"] and "-o none" in closed["run"]
    assert closed["if"].startswith("always()")
    assert opened["if"] == "inputs.cloud == 'azure'"


def test_the_code_owners_cover_the_script_and_the_workflows():
    owners = (ROOT / ".github" / "CODEOWNERS").read_text()
    for path in ("/scripts/lakebase_administrator_files.py", "/.github/"):
        assert re.search(rf"(?m)^{re.escape(path)}\s+@UstDoesTech$", owners), path


# ---- the builder script, run on made-up values ------------------------------------------------------------------

ID = "0a0a0a0a-1111-2222-3333-44444444444a"
GOOD = {
    "LAKEBASE_ADMIN_WORKSPACE": "https://workspace.example.invalid",
    "LAKEBASE_ADMIN_CLIENT_ID": ID,
    "LAKEBASE_ADMIN_CLIENT_SECRET": "SENTINEL-secret-value",
    "LAKEBASE_ADMIN_ENDPOINT": "projects/p-one/branches/production/endpoints/primary",
    "LAKEBASE_ADMIN_CONN": f"host=db.example.invalid port=5432 user={ID} dbname=databricks_postgres sslmode=require",
}


_counter = [0]


def run(tmp_path, **over):
    env = {k: v for k, v in os.environ.items() if not k.startswith("LAKEBASE_")}
    env.update({**GOOD, **over})
    env = {k: v for k, v in env.items() if v is not None}
    _counter[0] += 1
    out = tmp_path / f"bundle-{_counter[0]}.json"
    done = subprocess.run([str(SCRIPT), str(out)], env=env, capture_output=True, text=True)
    return done, out


def test_the_builder_writes_the_two_entries_privately_and_prints_only_a_count(tmp_path):
    done, out = run(tmp_path)
    assert done.returncode == 0 and done.stdout == "lakebase administrator: entries 2\n" and done.stderr == ""
    assert oct(out.stat().st_mode & 0o777) == "0o600"
    bundle = json.loads(out.read_text())
    assert set(bundle) == {"admin-oauth.json", "admin.conn"}
    oauth = json.loads(bundle["admin-oauth.json"])
    assert oauth == {
        "workspace": "https://workspace.example.invalid", "client_id": ID,
        "endpoint": GOOD["LAKEBASE_ADMIN_ENDPOINT"], "client_secret": "SENTINEL-secret-value",
    }
    assert bundle["admin.conn"] == GOOD["LAKEBASE_ADMIN_CONN"]


def test_the_builder_makes_the_federation_form_when_there_is_no_client_secret(tmp_path):
    done, out = run(tmp_path, LAKEBASE_ADMIN_CLIENT_SECRET=None, LAKEBASE_ADMIN_FEDERATION_IDENTITY="aws",
                    LAKEBASE_ADMIN_FEDERATION_AUDIENCE="databricks-audience")
    assert done.returncode == 0, done.stderr
    oauth = json.loads(json.loads(out.read_text())["admin-oauth.json"])
    assert "client_secret" not in oauth and oauth["identity"] == "aws" and oauth["audience"] == "databricks-audience"
    # Neither a secret nor the federation pair is a refusal.
    done, out = run(tmp_path, LAKEBASE_ADMIN_CLIENT_SECRET=None)
    assert done.returncode != 0 and not out.exists()


def test_the_builder_refuses_each_bad_value_by_naming_the_setting_and_never_quotes_a_value(tmp_path):
    cases = {
        "LAKEBASE_ADMIN_WORKSPACE": ["http://workspace.example.invalid", "https://workspace.example.invalid/path", ""],
        "LAKEBASE_ADMIN_CLIENT_ID": [ID.upper(), "not-an-id", ""],
        "LAKEBASE_ADMIN_ENDPOINT": ["projects/p", "branches/x", ""],
        "LAKEBASE_ADMIN_CLIENT_SECRET": ["has a space"],
        "LAKEBASE_ADMIN_CONN": [
            f"host=db.example.invalid user={ID} dbname=d password=SENTINEL-pw",  # a password
            f"host=db.example.invalid user=someone-else dbname=d",  # not the administrator's id
            f"user={ID} dbname=d",  # no host
            "host=h\nuser=x",  # two lines
            "",
        ],
    }
    for setting, values in cases.items():
        for value in values:
            done, out = run(tmp_path, **{setting: value})
            assert done.returncode != 0 and not out.exists(), (setting, value)
            assert done.stdout == "" and setting in done.stderr, (setting, value, done.stderr)
            for leaked in (value, "SENTINEL", "example.invalid", ID):
                if leaked:
                    assert leaked not in done.stderr, (setting, leaked)


def test_the_builder_never_prints_a_value_even_on_success_or_with_the_secret_set(tmp_path):
    done, _ = run(tmp_path)
    assert "SENTINEL" not in done.stdout + done.stderr and ID not in done.stdout + done.stderr
    text = SCRIPT.read_text()
    assert "print(f" in text and not re.search(r"print\([^)]*(oauth|bundle|conn|secret)\b[^)]*\)", text.replace("print(f\"lakebase administrator: entries {len(bundle)}\")", ""))


# ---- the documents ---------------------------------------------------------------------------------------------


def test_the_documents_name_the_environment_every_secret_and_that_an_agent_never_dispatches_it():
    assert "lakebase-administrator" in DOC and "rotate-credentials" in DOC
    for name in sorted(CREDENTIALS | SECRET_NAMES):
        assert f"`{name}`" in DOC, name
    assert "never dispatch" in DOC.lower()
    assert "lakebase-administrator" in RUNBOOK and "Nothing yet carries" not in RUNBOOK
