"""I-01sd: what the Google Cloud import of the pinned Flatcar release needs, what its job may do,
and who uses the result.

These read the OpenTofu files and the workflow as text. They do not run tofu or Google Cloud.
"""

import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
REGISTRIES = ROOT / "infra" / "envs" / "uk" / "registries"
TF = (REGISTRIES / "flatcar_import_gcp.tf").read_text()
WORKFLOW = ROOT / ".github" / "workflows" / "publish-images.yml"
LAYERS = ["control-plane", "api", "cells"]


def job():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["flatcar-gcp-image"]


def step(prefix):
    return next(s for s in job()["steps"] if s.get("name", "").startswith(prefix))


def names():
    return [s.get("name") for s in job()["steps"]]


def runs():
    return "\n".join(s.get("run", "") for s in job()["steps"])


# --- the bucket ----------------------------------------------------------------------------------


def test_the_bucket_is_private_uniform_in_the_geos_region_and_keeps_no_deleted_file():
    b = re.search(r'(?ms)^resource "google_storage_bucket" "flatcar_import" \{.*?^\}', TF).group(0)
    assert "uniform_bucket_level_access = true" in b
    assert 'public_access_prevention    = "enforced"' in b
    assert "location      = module.regions.gcp[0]" in b
    assert "retention_duration_seconds = 0" in b
    assert "force_destroy = local.disposable" in b
    assert re.search(r"age = 7\s+\}\s+action \{\s+type = \"Delete\"", b)
    assert "AbortIncompleteMultipartUpload" in b
    for bad in ("allUsers", "allAuthenticatedUsers", "google_storage_bucket_iam", "google_storage_bucket_access_control", "default_object_acl", "predefined_acl", "public_access_prevention    = \"inherited\""):
        assert bad not in TF, bad
    # Encryption is Google's own, which is always on. No key is made or named here.
    assert "kms" not in TF.lower() or "Google-managed" in TF


def test_the_bucket_name_is_in_the_geo_and_unique_to_the_project_and_no_key_or_role_is_made():
    assert '"ledger-${local.geo}-flatcar-import-${data.google_project.current.project_id}"' in TF
    assert 'component = "flatcar-import"' in TF
    for bad in ("google_service_account", "google_project_iam", "google_kms", "hmac", "signed_url"):
        assert bad not in TF, bad


def test_the_layer_gives_the_bucket_and_region_to_anyone_who_wants_them_and_prints_no_secret():
    out = (REGISTRIES / "outputs.tf").read_text()
    m = re.search(r'(?ms)^output "flatcar_import_gcp" \{.*?^\}', out).group(0)
    assert "google_storage_bucket.flatcar_import.name" in m and "google_storage_bucket.flatcar_import.location" in m
    assert "sensitive" not in m
    assert 'output "flatcar_import"' in out and 'output "flatcar_import_azure"' in out


# --- the workflow job ----------------------------------------------------------------------------


def test_the_job_runs_only_for_its_choice_from_main_for_the_owner_after_approval():
    j = job()
    assert "github.ref == 'refs/heads/main'" in j["if"]
    assert "github.actor == github.repository_owner" in j["if"]
    assert "inputs.image == 'flatcar-gcp'" in j["if"]
    assert j["environment"] == "infra-apply"
    wf = yaml.safe_load(WORKFLOW.read_text())
    assert "inputs.image != 'flatcar-gcp'" in wf["jobs"]["publish"]["if"], "the registry job never runs for it"
    assert "flatcar-gcp" in wf.get("on", wf.get(True))["workflow_dispatch"]["inputs"]["image"]["options"]


def test_the_job_signs_in_to_google_cloud_only_and_holds_no_package_aws_or_azure_right():
    j = job()
    assert j["permissions"] == {"contents": "read", "id-token": "write"}
    text = yaml.safe_dump(j)
    for bad in ("aws-actions", "azure/login", "AWS_", "AZURE_", "packages", "docker login", "skopeo", "TOFU_BACKEND_CONFIG", "tofu "):
        assert bad not in text, bad
    assert set(re.findall(r"secrets\.(\w+)", text)) == {"GCP_WORKLOAD_IDENTITY_PROVIDER", "GCP_SERVICE_ACCOUNT"}
    auth = step("Google Cloud")["uses"]
    assert auth.startswith("google-github-actions/auth@") and re.search(r"@[0-9a-f]{40}$", auth)


def test_the_job_never_applies_replaces_or_deletes_what_is_kept():
    run = runs()
    assert not re.search(r"\b(tofu|terraform)\s+(apply|destroy|import|refresh)\b", run)
    for bad in ("images delete", "images deprecate", "buckets delete", "buckets update", "add-iam-policy-binding", "set-iam-policy", "projects ", "service-accounts", "--no-clobber=false", "gsutil", "--clobber"):
        assert bad not in run, bad
    # The only thing it removes is the one disk file it put in the bucket.
    assert re.findall(r"gcloud storage rm \S+", run) == ['gcloud storage rm "gs://$BUCKET/$KEY"']
    assert step("Take the disk file")["if"].startswith("always()")


def test_the_job_checks_the_file_against_the_pin_before_anything_leaves_the_runner():
    n = names()
    assert n.index(step("Download")["name"]) < n.index(step("Put the disk file")["name"]) < n.index(step("Make the Compute Engine image")["name"])
    dl = step("Download")["run"]
    assert "sha256sum --check --strict" in dl and "does not match the sha256 pinned" in dl and "gh release download" in dl
    pin = step("Check the inputs")["run"]
    assert r"[0-9a-f]{64}" in pin and "has no sha256 pinned" in pin and r"flatcar_production_gce\.tar\.gz" in pin


def test_the_job_refuses_a_bucket_that_is_not_the_private_uk_import_bucket():
    s = step("Find the bucket")["run"]
    for want in ('== "flatcar-import"', '"uniform_bucket_level_access") is True', '== "enforced"', '"EUROPE-WEST2"'):
        assert want in s, want
    assert 'bucket="ledger-$GEO-flatcar-import-$project"' in s
    # The region it insists on is the geo's.
    geos = json.load(open(ROOT / "infra" / "geos.json"))
    assert geos["geos"]["uk"]["gcp"] == ["europe-west2"]
    assert "europe-west2" in step("Make the Compute Engine image")["run"]


def test_the_job_masks_the_project_and_the_bucket_and_drops_googles_output():
    s = step("Find the bucket")["run"]
    assert 'echo "::add-mask::$project"' in s and 'echo "::add-mask::$bucket"' in s
    assert s.index("::add-mask::$bucket") < s.index("gcloud storage buckets describe")
    script = runs().replace("\\\n", " ")
    calls = [l for l in script.splitlines() if re.search(r"(^|\$\()\s*gcloud ", l.strip()) or "gcloud " in l and "=$(" in l]
    assert len(calls) >= 6
    for line in calls:
        assert "/dev/null" in line or "> \"$RUNNER_TEMP" in line, line


def test_the_job_makes_an_image_named_labelled_and_featured_as_the_layers_and_machines_need():
    img = step("Make the Compute Engine image")["run"]
    assert 'gcloud compute images create "$IMAGE_NAME"' in img
    # The machines turn on vTPM and integrity monitoring, which need a UEFI-compatible image.
    assert "UEFI_COMPATIBLE" in img
    assert "sha256=$SHA256" in img
    assert "--storage-location europe-west2" in img
    pin = step("Check the inputs")["run"]
    assert "IMAGE_NAME=ledger-flatcar-{f['channel']}-{f['version'].replace('.', '-')}" in pin
    check = step("Stop if the image")["run"]
    assert "was not made from the pinned file" in check and "DONE=true" in check
    for later in ("Download", "Put the disk file", "Make the Compute Engine image"):
        assert step(later)["if"] == "env.DONE != 'true'", later


def test_the_machines_that_use_the_image_need_it_to_be_uefi_compatible():
    for module in ("api/gcp", "postgres/gcp-self-hosted"):
        assert "enable_vtpm                 = true" in (ROOT / "infra" / "modules" / module / "main.tf").read_text()


# --- the layers ----------------------------------------------------------------------------------


def test_each_google_layer_uses_the_image_this_project_made_and_not_the_flatcar_projects():
    for layer in LAYERS:
        main = (ROOT / "infra" / "envs" / "uk" / layer / "main.tf").read_text()
        img = re.search(r'(?ms)^data "google_compute_image" "flatcar" \{.*?^\}', main).group(0)
        assert 'name = "ledger-flatcar-${local.flatcar.channel}-${local.flatcar_dashed}"' in img, layer
        assert "project" not in img, layer
    frozen = ()  # no layer is exempt: Europe is a live environment with the same layers and modules
    for path in list((ROOT / "infra").rglob("*.tf")) + list((ROOT / ".github").rglob("*.yml")) + list((ROOT / "docs").rglob("*.md")):
        if any(f in path.parents for f in frozen):
            continue
        assert "kinvolk-public" not in path.read_text() or path.name == "pinning-flatcar.md" or path.name == "credentialed-workflows.md", path


def test_the_image_name_the_workflow_makes_is_the_one_the_layers_look_up():
    manifest = json.load(open(ROOT / "infra" / "images.json"))["flatcar"]
    assert manifest["files"]["gcp"]["name"] == "flatcar_production_gce.tar.gz"
    assert re.fullmatch(r"[0-9a-f]{64}", manifest["files"]["gcp"]["sha256"])
    name = f"ledger-flatcar-{manifest['channel']}-{manifest['version'].replace('.', '-')}"
    assert re.fullmatch(r"[a-z]([-a-z0-9]{0,61}[a-z0-9])?", name)
