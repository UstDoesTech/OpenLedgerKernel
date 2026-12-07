"""The Up and Down workflows for a whole environment keep the guards of infra-apply (I-04c, I-04d, D-27).

These read .github/workflows/infra-environment.yml as data, and run its two small scripts on made-up
input. They do not run the workflow.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / ".github" / "workflows" / "infra-environment.yml"
SCRIPTS = ROOT / "scripts"
WF = yaml.safe_load(PATH.read_text())
TEXT = PATH.read_text()
CODE = re.sub(r"(?m)^\s*#.*$", "", TEXT)


def steps(job):
    return WF["jobs"][job]["steps"]


def reverse_loop() -> str:
    return next(s for s in steps("down") if s.get("name") == "Work through the environment in reverse")["run"]


def loop() -> str:
    return next(s for s in steps("up") if s.get("name") == "Work through the environment")["run"]


def test_only_a_person_dispatching_it_starts_a_run():
    assert set(WF.get("on", WF.get(True))) == {"workflow_dispatch"}
    for bad in ("pull_request", "\npush:", "  push:", "schedule:", "workflow_call", "workflow_run"):
        assert bad not in CODE, bad


def test_both_jobs_run_only_from_main_and_only_for_the_owner():
    for job in WF["jobs"].values():
        assert "github.ref == 'refs/heads/main'" in job["if"]
        assert "github.actor == github.repository_owner" in job["if"]


def test_up_and_down_each_wait_for_one_approval_after_the_list_and_nothing_else_asks():
    jobs = WF["jobs"]
    for name in ("up", "down"):
        assert jobs[name]["environment"] == "infra-apply"
        assert jobs[name]["needs"] == "list"
        assert f"inputs.action == '{name}'" in jobs[name]["if"]
    assert "environment" not in jobs["list"], "the list job holds no secret and asks for no approval"
    assert [name for name, job in jobs.items() if job.get("environment") == "infra-apply"] == ["up", "down"]
    # The only other job that holds credentials is the read-only one that counts what is left.
    assert [name for name, job in jobs.items() if job.get("environment") not in (None, "infra-apply")] == ["leftovers"]


def test_the_list_job_has_no_cloud_access_and_no_secret():
    job = WF["jobs"]["list"]
    text = yaml.safe_dump(job)
    assert "secrets." not in text and "id-token" not in text and "configure-aws-credentials" not in text


def test_inputs_reach_scripts_only_through_the_environment_and_are_checked():
    assert "${{ inputs." not in re.sub(r"(?m)^\s*(INPUT_\w+|group):.*$", "", CODE)
    for name in ("list", "up", "down"):
        check = next(s for s in steps(name) if s.get("name") == "Check the inputs")["run"]
        assert "[a-z][a-z0-9-]{0,30}" in check
        assert "deployment.json" in check and "lifecycle.json" in check


def test_runs_for_one_environment_never_overlap_or_cancel():
    c = WF["concurrency"]
    assert c["cancel-in-progress"] is False
    assert "inputs.env" in c["group"]


def test_every_tofu_command_goes_through_quiet_and_is_neither_coloured_nor_interactive():
    for line in re.sub(r"\\\n\s*", " ", loop()).splitlines():
        line = line.strip()
        if re.search(r"\btofu\b.*\b(init|plan|show|apply|output|state)\b", line) and not line.startswith("#"):
            assert line.startswith("scripts/quiet.sh "), line
            if " tofu -chdir" in line and " show " not in line:
                assert "-no-color" in line and "-input=false" in line, line


def test_it_applies_only_the_saved_plan_and_only_after_the_gate_allows_it():
    run = loop()
    applies = [l.strip() for l in run.splitlines() if "apply" in l and "tofu" in l]
    assert len(applies) == 1 and applies[0].endswith('apply -no-color -input=false "$RUNNER_TEMP/tfplan"'), applies
    cases = dict(re.findall(r"^\s*(0|10|20|\*)\)\n(.*?);;", run, flags=re.M | re.S))
    assert "apply-$name" in cases["0"]
    assert "exit" not in cases["10"] and "nothing to change" in cases["10"]
    assert "exit 1" in cases["20"] and "destroy or replace" in cases["20"] and "tofu" not in cases["20"]
    assert "exit 1" in cases["*"]


def test_it_stops_at_an_image_that_is_not_published_and_names_the_image_and_the_workflow():
    run = loop()
    assert "scripts/image_published.sh" in run
    assert "publish-images workflow with image=$arg" in run and "infra/images.json" in run
    block = run[run.index('elif [ "$by" = "workflow" ]'):]
    assert "exit 1" in block.split("else")[0]


def test_it_can_resume_because_a_layer_with_nothing_to_change_is_skipped():
    assert "-reconfigure" in loop()
    assert "has nothing to change" in loop()


def test_nothing_prints_a_plan_an_identifier_or_an_output():
    for line in re.sub(r"\\\n\s*", " ", loop()).splitlines():
        line = line.strip()
        if re.search(r"\b(cat|head|tail|tee|less|more|sed|awk|jq)\b", line):
            raise AssertionError(line)
        if re.search(r"plan\.json|tfplan|\.log\b|LOG_DIR", line):
            ok = line.startswith("scripts/quiet.sh") or line.startswith("rm -f") or "scripts/plan_gate.py" in line or line.startswith('echo "LOG_DIR')
            assert ok, line
    assert "tofu output" not in TEXT
    assert "plan-text" in loop(), "the readable plan goes to a file in the log directory"
    # The plan JSON holds raw values: it is read for counts, then removed, and never kept.
    assert 'rm -f "$RUNNER_TEMP/plan.json"' in loop()
    assert "plan.json" not in (SCRIPTS / "keep_logs.sh").read_text()


def test_the_summary_holds_only_layer_names_counts_and_the_run_id():
    written = [l.strip() for l in loop().splitlines() + reverse_loop().splitlines() if "GITHUB_STEP_SUMMARY" in l]
    assert written
    for line in written:
        assert not re.search(r"\$(ROOT|LOG_DIR|BACKEND|PLAN_STORE|AWS|AZURE|GCP|TF_VAR)", line), line
    show = next(s for s in steps("list") if s.get("name") == "Show the order")["run"]
    assert "environment_sequence.py --summary" in show and "$GITHUB_RUN_ID" in show


def test_no_cloud_secret_is_stored_and_only_tf_var_secrets_pass_to_opentofu():
    for bad in ("AZURE_CLIENT_SECRET", "ARM_CLIENT_SECRET", "az login", "AWS_SECRET_ACCESS_KEY", "--default-action"):
        assert bad not in TEXT, bad
    for job in ("up", "down"):
        run = next(s for s in steps(job) if s.get("name") == "Pass the TF_VAR_ secrets to OpenTofu")["run"]
        assert 'name.startswith("TF_VAR_")' in run
        env = WF["jobs"][job]["env"]
        for name in ("BACKEND_CONFIG", "PLAN_STORE", "AWS_ROLE_ARN"):
            assert env[name].startswith("${{ secrets.")


@pytest.mark.parametrize("job", ["up", "down"])
def test_the_key_vault_is_opened_for_the_run_only_and_closed_even_after_a_failure(job):
    order = [s.get("name") for s in steps(job)]
    opener = next(s for s in steps(job) if s.get("name") == "Open the Azure Key Vault to this run")
    closer = steps(job)[-1]
    assert closer["name"] == "Close the Azure Key Vault again" and "always()" in closer["if"]
    assert order.index("Azure (federated)") < order.index(opener["name"]) < order.index("Pass the TF_VAR_ secrets to OpenTofu")
    assert '"$ip/32"' in opener["run"] and '"$RUNNER_IP/32"' in closer["run"] and "-o none" in opener["run"] + closer["run"]
    assert "0.0.0.0" not in opener["run"] + closer["run"]


@pytest.mark.parametrize("job", ["up", "down"])
def test_logs_are_kept_before_the_vault_closes_even_after_a_failure(job):
    keep = steps(job)[-2]
    assert keep["name"].startswith("Keep the logs") and keep["if"] == "always()"
    assert keep["run"] == f"scripts/keep_logs.sh {job}"


def test_third_party_actions_are_pinned_to_a_commit_and_permissions_are_least():
    for job in WF["jobs"].values():
        for s in job["steps"]:
            if "uses" in s:
                assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", s["uses"]), s["uses"]
    assert WF["permissions"] == {"contents": "read"}
    for job in ("up", "down"):
        assert WF["jobs"][job]["permissions"] == {"contents": "read", "id-token": "write"}
    assert "id-token" not in WF["jobs"]["list"]["permissions"]


def test_the_scripts_are_covered_by_the_code_owners():
    owners = (ROOT / ".github" / "CODEOWNERS").read_text()
    for path in ("/scripts/plan_gate.py", "/scripts/environment_sequence.py", "/scripts/image_published.sh", "/scripts/count_leftovers.py", "/scripts/leftover_listing.sh"):
        assert re.search(rf"(?m)^{re.escape(path)}\s+@UstDoesTech$", owners), path


# --- Down ---

def test_down_needs_the_typed_name_and_a_disposable_environment_before_anything_else():
    check = next(s for s in steps("down") if s.get("name") == "Check the inputs")["run"]
    assert '[ "$INPUT_CONFIRM" = "$INPUT_ENV" ]' in check
    assert 'scripts/environment_sequence.py --down "$INPUT_ENV"' in check
    assert WF["jobs"]["down"]["env"]["INPUT_CONFIRM"] == "${{ inputs.confirm }}"
    assert "INPUT_CONFIRM" not in WF["jobs"]["up"]["env"]
    # Nothing that touches the cloud comes before the check.
    order = [s.get("name") for s in steps("down")]
    assert order.index("Check the inputs") < order.index("AWS (federated)")


def test_down_destroys_each_layer_only_from_a_saved_destroy_plan_the_gate_allowed():
    run = reverse_loop()
    applies = [l.strip() for l in run.splitlines() if re.search(r"\btofu\b.* apply ", l)]
    assert len(applies) == 2 and all(a.endswith('apply -no-color -input=false "$RUNNER_TEMP/tfplan"') for a in applies), applies
    # the first apply is the in-place alignment, and only a destroy-only environment whose plan passed the align gate reaches it
    assert 'quiet.sh "align-$name"' in applies[0] and 'quiet.sh "destroy-$name"' in applies[1], applies
    before = run[: run.index(applies[0])]
    assert before.rindex('[ "$DESTROY_ONLY" = yes ]') < before.rindex("plan_gate.py --align") < before.rindex('if [ "$align" -eq 0 ]'), before
    assert "plan -destroy -no-color -input=false" in run
    assert "plan_gate.py --destroy" in run and "plan_gate.py --current" in run
    assert run.index("plan_gate.py --current") < run.index("plan -destroy") < run.index("plan_gate.py --destroy") < run.rindex("apply -no-color")
    cases = dict(re.findall(r"^\s*(0|10|20|\*)\)\n(.*?);;", run, flags=re.M | re.S))
    assert "destroy-$name" in cases["0"] and "exit" not in cases["10"] and "exit 1" in cases["20"] and "tofu" not in cases["20"]


def test_down_stops_at_a_layer_whose_state_no_longer_matches_its_code_and_says_what_to_do():
    run = reverse_loop()
    block = run[run.index("plan_gate.py --current"):run.index("plan -destroy")]
    assert 'if [ "$rc" -ne 0 ]' in block and "exit 1" in block and "with up" in block


def test_down_is_resumable_and_goes_in_reverse():
    run = reverse_loop()
    assert "-reconfigure" in run and "nothing left to destroy" in run
    assert 'environment_sequence.py --down "$INPUT_ENV"' in run


def test_down_prints_no_plan_identifier_or_output_and_every_tofu_command_is_quiet():
    for line in re.sub(r"\\\n\s*", " ", reverse_loop()).splitlines():
        line = line.strip()
        assert not re.search(r"\b(cat|head|tail|tee|less|more|sed|awk|jq)\b", line), line
        if re.search(r"\btofu\b.*\b(init|plan|show|apply|output|state)\b", line):
            assert line.startswith("scripts/quiet.sh "), line
            if " tofu -chdir" in line and " show " not in line:
                assert "-no-color" in line and "-input=false" in line, line
    assert 'rm -f "$RUNNER_TEMP/plan.json"' in reverse_loop()


def test_the_list_shows_the_reverse_order_for_down():
    show = next(s for s in steps("list") if s.get("name") == "Show the order")["run"]
    assert 'environment_sequence.py --down --summary "$INPUT_ENV"' in show
    assert WF["jobs"]["list"]["env"]["INPUT_ACTION"] == "${{ inputs.action }}"


def test_only_a_person_can_name_the_environment_and_there_is_one_environment_for_each_run():
    inputs = WF.get("on", WF.get(True))["workflow_dispatch"]["inputs"]
    assert inputs["env"]["type"] == "string" and inputs["confirm"]["required"] is False
    assert inputs["action"]["options"] == ["list", "up", "down"]
    assert not re.search(r"for (env|e) in|--all|matrix", CODE)


# --- What is left after Down (I-04e) ---

def leftovers():
    return WF["jobs"]["leftovers"]


def test_the_leftover_check_runs_only_after_down_with_the_read_only_identity():
    job = leftovers()
    assert job["environment"] == "infra-plan" and job["needs"] == "down"
    assert "inputs.action == 'down'" in job["if"] and "github.ref == 'refs/heads/main'" in job["if"]
    assert "github.actor == github.repository_owner" in job["if"]
    assert job["permissions"] == {"contents": "read", "id-token": "write"}
    text = PATH.read_text()
    block = text[text.index("  leftovers:\n"):]
    assert "tofu" not in block and "apply" not in block.replace("approval", "") and "AWS_SECRET" not in block


def test_the_leftover_check_prints_only_counts_and_keeps_the_listings_in_the_plan_store():
    run = next(s for s in steps("leftovers") if s.get("name") == "Count what is left")["run"]
    assert 'scripts/quiet.sh leftover-listing scripts/leftover_listing.sh "$INPUT_ENV"' in run
    assert 'export OUT="$LOG_DIR/listings"' in run
    assert 'python3 scripts/count_leftovers.py count "$INPUT_ENV" "$OUT" | tee -a "$GITHUB_STEP_SUMMARY"' in run
    for line in run.splitlines():
        assert not re.search(r"\b(cat|head|tail|less|more|sed|awk|jq|aws|az|gcloud)\b", line), line
    keep = steps("leftovers")[-1]
    assert keep["if"] == "always()" and keep["run"] == "scripts/keep_logs.sh leftovers"


def test_the_listing_script_only_lists_and_describes():
    text = re.sub(r"(?m)^\s*#.*$", "", (SCRIPTS / "leftover_listing.sh").read_text())
    for verb in ("delete", "create", "update", "put-", "remove", "destroy", "apply", "set-"):
        assert verb not in text, verb
    for call in re.findall(r"\b(aws \w+ [\w-]+|az \w+ \w+|gcloud \w+ [\w-]+)", text):
        assert re.fullmatch(r"aws resourcegroupstaggingapi get-resources|aws kms describe-key|az group list|gcloud asset search-all-resources", call), call


def test_every_layer_tags_what_it_makes_with_the_environment():
    envdir = ROOT / "infra" / "envs" / "uk"
    for layer in sorted(p.parent for p in envdir.glob("*/main.tf")):
        main = (layer / "main.tf").read_text()
        assert "env_name = basename(dirname(abspath(path.module)))" in (layer / "environment.tf").read_text()
        if 'provider "aws"' in main:
            assert "default_tags {\n    tags = { ledger_environment = local.env_name }" in main, layer.name
        if 'provider "google"' in main:
            assert "default_labels = { ledger_environment = local.env_name }" in main, layer.name
    network = (envdir / "network" / "main.tf").read_text()
    assert "tags     = { ledger_environment = local.env_name }" in network
    assert "tags           = { ledger_environment = local.env_name }" in (envdir / "identities" / "main.tf").read_text()


# --- The scripts, on made-up input. ---

def run(*args, **kw):
    return subprocess.run([sys.executable, "-I", *map(str, args)], capture_output=True, text=True, **kw)


def plan(tmp_path, *actions):
    f = tmp_path / "plan.json"
    f.write_text(json.dumps({"resource_changes": [{"address": "secret.name", "change": {"actions": a}} for a in actions]}))
    return f


@pytest.mark.parametrize(
    "actions, code",
    [
        ([["create"], ["update"]], 0),
        ([["no-op"], ["read"]], 10),
        ([], 10),
        ([["create"], ["delete"]], 20),
        ([["delete", "create"]], 20),
        ([["create", "delete"]], 20),
    ],
)
def test_the_gate_applies_skips_or_refuses_and_prints_only_counts(tmp_path, actions, code):
    r = run(SCRIPTS / "plan_gate.py", plan(tmp_path, *actions))
    assert r.returncode == code
    assert re.fullmatch(r"Plan: \d+ to add, \d+ to change, \d+ to destroy, \d+ to replace\.\n", r.stdout)
    assert "secret.name" not in r.stdout + r.stderr


def test_the_gate_never_echoes_a_file_it_cannot_read(tmp_path):
    f = tmp_path / "plan.json"
    f.write_text('{"password": "hunter2", "resource_changes": [{"change": {"actions": ["explode"]}}]}')
    r = run(SCRIPTS / "plan_gate.py", f)
    assert r.returncode == 1 and "hunter2" not in r.stdout + r.stderr and "explode" not in r.stdout + r.stderr


def test_the_sequence_for_the_uk_environment_matches_its_lifecycle_file():
    r = run(SCRIPTS / "environment_sequence.py", "uk")
    assert r.returncode == 0
    life = json.loads((ROOT / "infra/envs/uk/lifecycle.json").read_text())
    assert [l.split()[1] for l in r.stdout.splitlines() if l.startswith("layer ")] == life["layers"]
    lines = r.stdout.splitlines()
    assert lines.index("layer registries") < lines.index("step publish-etcd workflow etcd") < lines.index("layer control-plane")
    assert lines.index("layer cell-first") < lines.index("step publish-api workflow api") < lines.index("layer api")


def test_the_sequence_refuses_a_bad_name_and_a_missing_digest(tmp_path, monkeypatch):
    assert run(SCRIPTS / "environment_sequence.py", "../etc").returncode == 1
    assert run(SCRIPTS / "environment_sequence.py", "no-such-environment").returncode == 1
    sys.path.insert(0, str(SCRIPTS))
    import environment_sequence as es

    life = json.loads((ROOT / "infra/envs/uk/lifecycle.json").read_text())
    images = json.loads((ROOT / "infra/images.json").read_text())
    images["api"]["digest"] = "latest"
    with pytest.raises(ValueError, match="image api has no digest"):
        es.sequence(life, images)


def test_the_image_check_refuses_an_unknown_image_and_prints_nothing():
    r = subprocess.run([str(SCRIPTS / "image_published.sh"), "no-such-image"], capture_output=True, text=True, env={"ROOT": "x", "PATH": "/usr/bin:/bin"}, cwd=ROOT)
    assert r.returncode == 2 and r.stdout == "" and r.stderr == ""


@pytest.mark.parametrize(
    "mode, actions, code",
    [
        ("--current", [["create"]], 0),
        ("--current", [], 0),
        ("--current", [["update"]], 20),
        ("--current", [["create", "delete"]], 20),
        ("--current", [["delete"]], 20),
        ("--align", [["update"], ["update"]], 0),
        ("--align", [["update"], ["no-op"]], 0),
        ("--align", [], 20),
        ("--align", [["no-op"]], 20),
        ("--align", [["update"], ["create"]], 20),
        ("--align", [["update"], ["delete"]], 20),
        ("--align", [["update"], ["delete", "create"]], 20),
        ("--skip", [["create"], ["update"]], 0),
        ("--skip", [["create"]], 0),
        ("--skip", [["update"]], 20),
        ("--skip", [], 20),
        ("--skip", [["create"], ["delete"]], 20),
        ("--skip", [["create"], ["delete", "create"]], 20),
        ("--destroy", [["delete"], ["delete"]], 0),
        ("--destroy", [], 10),
        ("--destroy", [["no-op"]], 10),
        ("--destroy", [["create"]], 20),
        ("--destroy", [["update"]], 20),
        ("--destroy", [["delete"], ["delete", "create"]], 20),
    ],
)
def test_the_down_gates(tmp_path, mode, actions, code):
    r = run(SCRIPTS / "plan_gate.py", mode, plan(tmp_path, *actions))
    assert r.returncode == code
    assert "secret.name" not in r.stdout + r.stderr


def test_the_reverse_sequence_is_the_layers_backwards_and_refuses_what_is_not_disposable(tmp_path):
    r = run(SCRIPTS / "environment_sequence.py", "--down", "uk")
    life = json.loads((ROOT / "infra/envs/uk/lifecycle.json").read_text())
    assert r.returncode == 0 and [l.split()[1] for l in r.stdout.splitlines()] == list(reversed(life["layers"]))
    assert "step" not in r.stdout
    sys.path.insert(0, str(SCRIPTS))
    import environment_sequence as es

    with pytest.raises(ValueError, match="not mark this environment disposable"):
        es.teardown({**life, "disposable": False})
    with pytest.raises(ValueError, match="lists no layers"):
        es.teardown({**life, "layers": []})
    assert run(SCRIPTS / "environment_sequence.py", "--down", "../etc").returncode == 1


def listing(tmp_path, aws=(), states=(), azure=None, gcp=None):
    (tmp_path / "aws-eu-west-2.json").write_text(json.dumps({"ResourceTagMappingList": [{"ResourceARN": a} for a in aws]}))
    (tmp_path / "aws-kms-states.txt").write_text("".join(f"{a} {s}\n" for a, s in states))
    if azure is not None:
        (tmp_path / "azure.json").write_text(json.dumps(azure))
    if gcp is not None:
        (tmp_path / "gcp.json").write_text(json.dumps(gcp))
    return tmp_path


KEY = "arn:aws:kms:eu-west-2:123456789012:key/0a1b2c3d-0000-1111-2222-333344445555"
BUCKET = "arn:aws:s3:::secret-bucket-name"


def test_nothing_left_passes_and_names_only_what_was_checked(tmp_path):
    r = run(SCRIPTS / "count_leftovers.py", "count", "uk", listing(tmp_path))
    assert r.returncode == 0 and "AWS: 0 left" in r.stdout and "Azure: not checked." in r.stdout
    assert "Nothing is left in what was checked." in r.stdout


def test_a_key_waiting_to_be_deleted_is_not_a_leftover_but_any_other_resource_is(tmp_path):
    d = listing(tmp_path, aws=[KEY, BUCKET], states=[(KEY, "PendingDeletion")])
    r = run(SCRIPTS / "count_leftovers.py", "count", "uk", d)
    assert r.returncode == 1 and "AWS: 1 left, 1 key(s) waiting to be deleted." in r.stdout
    d = listing(tmp_path, aws=[KEY], states=[(KEY, "Enabled")])
    assert run(SCRIPTS / "count_leftovers.py", "count", "uk", d).returncode == 1


def test_azure_groups_count_only_when_they_carry_this_environment(tmp_path):
    d = listing(tmp_path, azure=[{"name": "rg-a", "tags": {"ledger_environment": "uk"}}, {"name": "rg-b", "tags": {"ledger_environment": "other"}}, {"name": "rg-c"}])
    r = run(SCRIPTS / "count_leftovers.py", "count", "uk", d)
    assert r.returncode == 1 and "Azure: 1 resource group(s) left." in r.stdout


def test_google_key_rings_and_keys_are_expected_to_remain(tmp_path):
    label = {"ledger_environment": "uk"}
    gcp = [
        {"assetType": "cloudkms.googleapis.com/KeyRing", "labels": label},
        {"assetType": "cloudkms.googleapis.com/CryptoKey", "labels": label},
        {"assetType": "compute.googleapis.com/Instance", "labels": label},
        {"assetType": "compute.googleapis.com/Instance", "labels": {"ledger_environment": "other"}},
    ]
    r = run(SCRIPTS / "count_leftovers.py", "count", "uk", listing(tmp_path, gcp=gcp))
    assert r.returncode == 1 and "Google Cloud: 1 left, 2 key ring(s) and key(s) that cannot be deleted." in r.stdout
    only_keys = [g for g in gcp[:2]]
    assert run(SCRIPTS / "count_leftovers.py", "count", "uk", listing(tmp_path, gcp=only_keys)).returncode == 0


def test_the_counts_never_print_an_address_a_name_or_an_error_text(tmp_path):
    d = listing(tmp_path, aws=[KEY, BUCKET], azure=[{"name": "rg-secret-name", "tags": {"ledger_environment": "uk"}}], gcp=[{"name": "//secret/name", "assetType": "x", "labels": {"ledger_environment": "uk"}}])
    r = run(SCRIPTS / "count_leftovers.py", "count", "uk", d)
    for secret in ("123456789012", "secret-bucket-name", "rg-secret-name", "//secret", "0a1b2c3d"):
        assert secret not in r.stdout + r.stderr, secret
    (tmp_path / "aws-eu-west-2.json").write_text('{"password": "hunter2"')
    broken = run(SCRIPTS / "count_leftovers.py", "count", "uk", tmp_path)
    assert broken.returncode == 3 and "hunter2" not in broken.stdout + broken.stderr
    assert run(SCRIPTS / "count_leftovers.py", "count", "../etc", tmp_path).returncode == 2


def test_the_regions_to_ask_come_from_the_geography():
    r = run(SCRIPTS / "count_leftovers.py", "regions", "uk")
    geos = json.loads((ROOT / "infra" / "geos.json").read_text())["geos"]
    assert r.stdout.split() == geos["uk"]["aws"]


def test_the_listing_script_refuses_a_bad_name_and_prints_nothing():
    r = subprocess.run([str(SCRIPTS / "leftover_listing.sh"), "../x"], capture_output=True, text=True, env={"OUT": "/tmp/x", "PATH": "/usr/bin:/bin"}, cwd=ROOT)
    assert r.returncode == 2 and r.stdout == "" and r.stderr == ""


def _layer_variables():
    """Every variable of every layer of every environment: name -> (has a default, text of its block)."""
    found = {}
    for path in (ROOT / "infra" / "envs").glob("*/*/variables.tf"):
        text = path.read_text()
        for m in re.finditer(r'(?ms)^variable "(\w+)" \{(.*?)^\}', text):
            found.setdefault(m.group(1), []).append(bool(re.search(r"^\s*default\s*=", m.group(2), re.M)))
    return found


def test_down_passes_every_tf_var_secret_a_layer_needs_and_only_names_ones_a_layer_takes():
    """Down once mapped one placeholder name, so it gave OpenTofu no variables and the first layer
    stopped with 'No value for required variable'. It names its secrets, not all of them."""
    step = next(s for s in steps("down") if s.get("name") == "Pass the TF_VAR_ secrets to OpenTofu")
    mapped = {k[len("TF_VAR_"):] for k in step["env"]}
    assert "EXAMPLE" not in mapped
    for key, value in step["env"].items():
        assert value == "${{ secrets." + key + " }}", key
    variables = _layer_variables()
    # Down passes what Up passes: every variable of every layer, by name, so a plan is the same in both.
    assert mapped == set(variables), (sorted(set(variables) - mapped), sorted(mapped - set(variables)))
    required = {name for name, defaults in variables.items() if not all(defaults)}
    assert required <= mapped
    # Down does not hold every secret, as Up does.
    assert "toJSON(secrets)" not in str(step)


def test_down_aligns_in_place_only_and_only_for_a_destroy_only_environment():
    run = reverse_loop()
    assert 'DESTROY_ONLY=$(python3 scripts/environment_sequence.py --destroy-only "$INPUT_ENV")' in run
    block = run[run.index("plan_gate.py --current"):run.index("plan -destroy")]
    assert block.index('"$DESTROY_ONLY" = yes') < block.index("plan_gate.py --align") < block.index("apply -no-color")
    # the plan file is kept until the align decision is made, then removed
    assert block.index("plan_gate.py --align") < block.index('rm -f "$RUNNER_TEMP/plan.json" "$RUNNER_TEMP/tfplan"')
    # anything the align gate refuses still stops Down with the old message
    assert 'if [ "$rc" -ne 0 ]; then' in block and "exit 1" in block


def test_the_destroy_only_flag_says_yes_for_europe_and_no_for_uk():
    assert run(SCRIPTS / "environment_sequence.py", "--destroy-only", "europe").stdout == "yes\n"
    assert run(SCRIPTS / "environment_sequence.py", "--destroy-only", "uk").stdout == "no\n"
    assert run(SCRIPTS / "environment_sequence.py", "--destroy-only", "../etc").returncode == 1


def test_down_leaves_a_layer_alone_when_something_was_deleted_outside_and_never_applies_that_plan():
    run = reverse_loop()
    block = run[run.index("plan_gate.py --current"):run.index("plan -destroy")]
    skip = block[block.index("plan_gate.py --skip"):]
    assert block.index('"$DESTROY_ONLY" = yes') < block.index("plan_gate.py --align") < block.index("plan_gate.py --skip")
    assert "tofu" not in skip.split('rm -f "$RUNNER_TEMP/plan.json"')[0], skip
    assert 'if [ "$skip" -eq 0 ]' in skip and "rc=0" in skip


def test_down_skips_a_layer_whose_state_is_empty_before_it_plans_anything():
    run = reverse_loop()
    assert run.index('"state-$name"') < run.index("state_resources.py") < run.index('"$has" -eq 10') < run.index("plan_gate.py --current")
    assert run.index("continue") < run.index("plan_gate.py --current") and "-reconfigure" in run
    assert run.index("-reconfigure") < run.index('"state-$name"')
    assert 'rm -f "$RUNNER_TEMP/state.json"' in run


def state(tmp_path, values):
    f = tmp_path / "state.json"
    f.write_text(json.dumps(values))
    return f


@pytest.mark.parametrize(
    "doc, code",
    [
        ({"format_version": "1.0"}, 10),
        ({"values": {"root_module": {"resources": [{"mode": "data", "address": "data.x.y"}]}}}, 10),
        ({"values": {"root_module": {"resources": [{"mode": "managed"}]}}}, 0),
        ({"values": {"root_module": {"resources": [{"mode": "data"}], "child_modules": [{"resources": [], "child_modules": [{"resources": [{"mode": "managed"}]}]}]}}}, 0),
    ],
)
def test_the_state_gate_counts_only_managed_resources_and_prints_only_a_count(tmp_path, doc, code):
    r = run(SCRIPTS / "state_resources.py", state(tmp_path, doc))
    assert r.returncode == code
    assert re.fullmatch(r"State: \d+ managed resources\.\n", r.stdout) and "data.x.y" not in r.stdout + r.stderr


def test_the_state_gate_never_echoes_a_file_it_cannot_read(tmp_path):
    f = tmp_path / "state.json"
    f.write_text('{"password": "hunter2", "values": 3}')
    r = run(SCRIPTS / "state_resources.py", f)
    assert r.returncode == 1 and "hunter2" not in r.stdout + r.stderr


def test_down_carries_on_when_the_key_vault_is_already_gone_but_up_does_not():
    # Down destroys the vault (private-access) and may run again after it, so a vault that is not
    # found is not an error there. Any other failure stops, and nothing is opened or added.
    def opener(job):
        return next(s for s in steps(job) if s.get("name") == "Open the Azure Key Vault to this run")["run"]
    down = opener("down")
    assert 'az keyvault show --name "$VAULT"' in down
    assert 'grep -q "ResourceNotFound"' in down
    assert down.index("ResourceNotFound") < down.index("api.ipify.org") < down.index("network-rule add")
    assert 'echo "::error::could not look up the Key Vault"' in down and "exit 1" in down
    assert "az keyvault show" not in opener("up")
