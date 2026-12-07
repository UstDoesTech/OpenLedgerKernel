"""I-01se: the environment's sequence imports Flatcar before any layer that starts a machine, and
stops with a plain message if an image is missing.

The check script runs here against stand-in `aws`, `az`, `gcloud`, `gh`, `tofu` commands, so no
cloud is touched.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = ROOT / "scripts"
MANIFEST = json.loads((ROOT / "infra" / "images.json").read_text())["flatcar"]
NAME = f"ledger-flatcar-{MANIFEST['channel']}-{MANIFEST['version']}"
GCP_NAME = NAME.replace(".", "-")
STEPS = {"publish-flatcar": "flatcar", "import-flatcar-aws": "flatcar-aws", "import-flatcar-azure": "flatcar-azure", "import-flatcar-gcp": "flatcar-gcp"}


def lifecycle():
    return json.loads((ROOT / "infra" / "envs" / "uk" / "lifecycle.json").read_text())


def test_each_flatcar_step_runs_publish_images_after_registries_and_before_every_layer_that_starts_a_machine():
    life = lifecycle()
    layers = life["layers"]
    found = {s["id"]: s for s in life["steps"] if s["id"] in STEPS}
    assert set(found) == set(STEPS)
    for step_id, image in STEPS.items():
        s = found[step_id]
        assert s["by"] == "workflow" and s["workflow"] == "publish-images" and s["inputs"] == {"image": image}
        assert s["after"] == "registries"
    for needs in ("control-plane", "cells", "api"):
        assert layers.index("registries") < layers.index(needs)


def test_the_sequence_puts_the_release_before_the_imports_and_all_before_the_control_plane():
    out = subprocess.run([sys.executable, str(SCRIPTS / "environment_sequence.py"), "uk"], capture_output=True, text=True, cwd=ROOT)
    assert out.returncode == 0
    lines = out.stdout.splitlines()
    at = lambda l: lines.index(l)
    assert at("layer registries") < at("step publish-flatcar workflow flatcar") < at("step import-flatcar-aws workflow flatcar-aws")
    assert at("step import-flatcar-aws workflow flatcar-aws") < at("step import-flatcar-azure workflow flatcar-azure") < at("step import-flatcar-gcp workflow flatcar-gcp") < at("layer control-plane")


def test_the_sequence_stops_before_it_starts_if_a_flatcar_file_has_no_pin():
    sys.path.insert(0, str(SCRIPTS))
    import environment_sequence as es

    images = json.loads((ROOT / "infra" / "images.json").read_text())
    es.sequence(lifecycle(), images)
    # Each step on its own, so the message names that step's image.
    for image, clouds in (("flatcar-aws", ["aws"]), ("flatcar-azure", ["azure"]), ("flatcar-gcp", ["gcp"]), ("flatcar", ["aws", "azure", "gcp"])):
        for cloud in clouds:
            broken = json.loads(json.dumps(images))
            del broken["flatcar"]["files"][cloud]["sha256"]
            life = {"layers": ["registries"], "steps": [{"id": "s", "after": "registries", "by": "workflow", "workflow": "publish-images", "inputs": {"image": image}}]}
            with pytest.raises(ValueError, match=f"image {image} has no sha256 pinned"):
                es.sequence(life, broken)
    # The other clouds' files do not matter to a single-cloud step.
    broken = json.loads(json.dumps(images))
    del broken["flatcar"]["files"]["gcp"]["sha256"]
    life = {"layers": ["registries"], "steps": [{"id": "s", "after": "registries", "by": "workflow", "workflow": "publish-images", "inputs": {"image": "flatcar-aws"}}]}
    assert es.sequence(life, broken)


# --- the check, with stand-in commands -----------------------------------------------------------


def stand_ins(tmp_path, **answers):
    """Write stand-in commands that answer as given and record how they were called."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    log = tmp_path / "calls.log"
    for cmd in ("aws", "az", "gcloud", "gh", "tofu"):
        answer = answers.get(cmd, "")
        code = answers.get(cmd + "_code", 0)
        (bin_dir / cmd).write_text(f'#!/usr/bin/env bash\necho "{cmd} $*" >> "{log}"\nprintf %b {json.dumps(answer)}\nexit {code}\n')
        (bin_dir / cmd).chmod(0o755)
    return bin_dir, log


def check(tmp_path, image, **answers):
    bin_dir, log = stand_ins(tmp_path, **answers)
    layer = tmp_path / "infra" / "envs" / "uk" / "registries"
    layer.mkdir(parents=True)
    (layer.parent / "deployment.json").write_text('{"geo": "uk"}')
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "ROOT": str(layer), "GITHUB_REPOSITORY": "owner/repo"}
    r = subprocess.run([str(SCRIPTS / "image_published.sh"), image], capture_output=True, text=True, env=env, cwd=ROOT)
    return r, log.read_text() if log.exists() else ""


def test_the_release_check_wants_all_three_kept_files(tmp_path):
    names = [f["name"] for f in MANIFEST["files"].values()]
    ok, calls = check(tmp_path / "a", "flatcar", gh="\n".join(names) + "\n")
    assert ok.returncode == 0 and ok.stdout == "" and ok.stderr == ""
    assert f"release view flatcar-{MANIFEST['version']}" in calls
    short, _ = check(tmp_path / "b", "flatcar", gh="\n".join(names[:2]) + "\n")
    assert short.returncode == 1
    none, _ = check(tmp_path / "c", "flatcar", gh="", gh_code=1)
    assert none.returncode == 1


def test_the_aws_check_finds_the_ami_by_owner_name_and_the_pinned_checksum(tmp_path):
    ok, calls = check(tmp_path / "a", "flatcar-aws", tofu='{"bucket": "x", "region": "eu-west-2"}', aws="ami-0123456789abcdef0")
    assert ok.returncode == 0 and ok.stdout == "" and ok.stderr == ""
    assert "--owners self" in calls and f"Name=name,Values={NAME}" in calls
    assert f"Name=tag:flatcar_sha256,Values={MANIFEST['files']['aws']['sha256']}" in calls
    missing, _ = check(tmp_path / "b", "flatcar-aws", tofu='{"bucket": "x", "region": "eu-west-2"}', aws="")
    assert missing.returncode == 1
    bad_region, _ = check(tmp_path / "c", "flatcar-aws", tofu='{"bucket": "x", "region": "; rm -rf"}', aws="ami-1")
    assert bad_region.returncode == 1
    no_layer, _ = check(tmp_path / "d", "flatcar-aws", tofu="", tofu_code=1, aws="ami-1")
    assert no_layer.returncode == 1


def test_the_azure_check_looks_in_the_geos_group_for_the_name_and_the_pinned_checksum(tmp_path):
    ok, calls = check(tmp_path / "a", "flatcar-azure", az=NAME + "\n")
    assert ok.returncode == 0 and ok.stdout == "" and ok.stderr == ""
    assert "--resource-group ledger-uk-images" in calls and NAME in calls and MANIFEST["files"]["azure"]["sha256"] in calls
    assert check(tmp_path / "b", "flatcar-azure", az="")[0].returncode == 1
    assert check(tmp_path / "c", "flatcar-azure", az="", az_code=1)[0].returncode == 1


def test_the_google_check_looks_for_the_dashed_name_and_the_pinned_checksum_in_the_description(tmp_path):
    ok, calls = check(tmp_path / "a", "flatcar-gcp", gcloud=GCP_NAME + "\n")
    assert ok.returncode == 0 and ok.stdout == "" and ok.stderr == ""
    assert f"name={GCP_NAME}" in calls and f"description~sha256={MANIFEST['files']['gcp']['sha256']}" in calls
    assert "--no-standard-images" in calls
    assert check(tmp_path / "b", "flatcar-gcp", gcloud="")[0].returncode == 1


def test_the_check_refuses_an_image_it_does_not_know_and_a_manifest_with_no_pin(tmp_path):
    assert check(tmp_path / "a", "flatcar-oracle")[0].returncode == 2
    assert check(tmp_path / "b", "../etc")[0].returncode == 2


def test_each_check_asks_one_cloud_only(tmp_path):
    for image, cloud, answers in (
        ("flatcar-azure", "az", {"az": NAME}),
        ("flatcar-gcp", "gcloud", {"gcloud": GCP_NAME}),
        ("flatcar-aws", "aws", {"aws": "ami-1", "tofu": '{"region": "eu-west-2"}'}),
    ):
        _, calls = check(tmp_path / image, image, **answers)
        called = {line.split()[0] for line in calls.splitlines()} - {"tofu"}
        assert called == {cloud}, (image, called)


# --- the workflow --------------------------------------------------------------------------------


def test_the_up_job_runs_the_check_for_every_workflow_step_and_can_read_releases():
    import yaml

    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "infra-environment.yml").read_text())
    up = wf["jobs"]["up"]
    assert up["env"]["GH_TOKEN"] == "${{ github.token }}"
    assert up["permissions"] == {"contents": "read", "id-token": "write"}
    text = yaml.safe_dump(up)
    assert text.count("image_published.sh") == 1
    # The check runs for any step that is by a workflow, so each Flatcar step is covered.
    run = next(s["run"] for s in up["steps"] if "image_published.sh" in s.get("run", ""))
    assert 'elif [ "$by" = "workflow" ]' in run and "image=$arg" in run
    assert re.search(r"::error::The \$arg image is not there yet", run)


def test_the_message_for_a_missing_image_names_the_image_and_the_workflow_and_no_identifier():
    run = (ROOT / ".github" / "workflows" / "infra-environment.yml").read_text()
    line = next(l for l in run.splitlines() if "is not there yet" in l)
    assert "publish-images workflow with image=$arg" in line
    for private in ("$SUBSCRIPTION", "$BUCKET", "account", "ami-"):
        assert private not in line
