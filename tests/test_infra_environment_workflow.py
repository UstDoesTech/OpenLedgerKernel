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
    assert [name for name, job in jobs.items() if "environment" in job] == ["up", "down"]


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
    for path in ("/scripts/plan_gate.py", "/scripts/environment_sequence.py", "/scripts/image_published.sh"):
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
    assert len(applies) == 1 and applies[0].endswith('apply -no-color -input=false "$RUNNER_TEMP/tfplan"'), applies
    assert "plan -destroy -no-color -input=false" in run
    assert "plan_gate.py --destroy" in run and "plan_gate.py --current" in run
    assert run.index("plan_gate.py --current") < run.index("plan -destroy") < run.index("plan_gate.py --destroy") < run.index("apply -no-color")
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


def test_the_sequence_for_the_europe_environment_matches_its_lifecycle_file():
    r = run(SCRIPTS / "environment_sequence.py", "europe")
    assert r.returncode == 0
    life = json.loads((ROOT / "infra/envs/europe/lifecycle.json").read_text())
    assert [l.split()[1] for l in r.stdout.splitlines() if l.startswith("layer ")] == life["layers"]
    lines = r.stdout.splitlines()
    assert lines.index("layer registries") < lines.index("step publish-etcd workflow etcd") < lines.index("layer control-plane")
    assert lines.index("layer cell-first") < lines.index("step publish-api workflow api") < lines.index("layer api")


def test_the_sequence_refuses_a_bad_name_and_a_missing_digest(tmp_path, monkeypatch):
    assert run(SCRIPTS / "environment_sequence.py", "../etc").returncode == 1
    assert run(SCRIPTS / "environment_sequence.py", "no-such-environment").returncode == 1
    sys.path.insert(0, str(SCRIPTS))
    import environment_sequence as es

    life = json.loads((ROOT / "infra/envs/europe/lifecycle.json").read_text())
    images = json.loads((ROOT / "infra/images.json").read_text())
    images["api"]["digest"] = "latest"
    with pytest.raises(ValueError, match="image api has no digest"):
        es.sequence(life, images)


def test_the_image_check_refuses_an_unknown_image_and_prints_nothing():
    r = subprocess.run([str(SCRIPTS / "image_published.sh"), "flatcar"], capture_output=True, text=True, env={"ROOT": "x", "PATH": "/usr/bin:/bin"}, cwd=ROOT)
    assert r.returncode == 2 and r.stdout == "" and r.stderr == ""


@pytest.mark.parametrize(
    "mode, actions, code",
    [
        ("--current", [["create"]], 0),
        ("--current", [], 0),
        ("--current", [["update"]], 20),
        ("--current", [["create", "delete"]], 20),
        ("--current", [["delete"]], 20),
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
    r = run(SCRIPTS / "environment_sequence.py", "--down", "europe")
    life = json.loads((ROOT / "infra/envs/europe/lifecycle.json").read_text())
    assert r.returncode == 0 and [l.split()[1] for l in r.stdout.splitlines()] == list(reversed(life["layers"]))
    assert "step" not in r.stdout
    sys.path.insert(0, str(SCRIPTS))
    import environment_sequence as es

    with pytest.raises(ValueError, match="not mark this environment disposable"):
        es.teardown({**life, "disposable": False})
    with pytest.raises(ValueError, match="lists no layers"):
        es.teardown({**life, "layers": []})
    assert run(SCRIPTS / "environment_sequence.py", "--down", "../etc").returncode == 1
