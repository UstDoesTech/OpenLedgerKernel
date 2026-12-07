"""The publish-images workflow keeps its safety properties.

These read .github/workflows/publish-images.yml as data. They do not run it.
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
PATH = ROOT / ".github" / "workflows" / "publish-images.yml"
INFRA_APPLY = ROOT / ".github" / "workflows" / "infra-apply.yml"


def load():
    return yaml.safe_load(PATH.read_text())


def job():
    return load()["jobs"]["publish"]


def steps():
    return job()["steps"]


def code():
    return re.sub(r"(?m)^\s*#.*$", "", PATH.read_text())


def named(prefix):
    return next(s for s in steps() if s.get("name", "").startswith(prefix))


def test_only_a_person_dispatching_it_starts_a_run_and_only_from_main():
    wf = load()
    assert set(wf.get("on", wf.get(True))) == {"workflow_dispatch"}
    assert "github.ref == 'refs/heads/main'" in job()["if"]
    assert "github.actor == github.repository_owner" in job()["if"]
    assert "inputs.image != 'flatcar'" in job()["if"], "the cloud job never runs for the Flatcar files"


def test_it_waits_for_the_approved_environment_with_least_permissions():
    assert job()["environment"] == "infra-apply"
    assert job()["permissions"] == {"contents": "read", "id-token": "write", "packages": "write"}
    assert load()["permissions"] == {"contents": "read"}


def test_it_never_applies_infrastructure_and_holds_no_stored_credential():
    text = code()
    assert not re.search(r"\b(tofu|terraform)\s+(apply|destroy|import|refresh)\b", text)
    allowed = {"AWS_ROLE_ARN", "AZURE_CLIENT_ID", "AZURE_TENANT_ID", "AZURE_SUBSCRIPTION_ID",
               "GCP_WORKLOAD_IDENTITY_PROVIDER", "GCP_SERVICE_ACCOUNT", "TOFU_BACKEND_CONFIG"}
    assert set(re.findall(r"secrets\.(\w+)", text)) <= allowed, "the only token is the run's own (github.token)"
    for bad in ("AWS_SECRET_ACCESS_KEY", "AWS_ACCESS_KEY_ID", "client-secret", "credentials_json", "creds:", "az login", "docker login"):
        assert bad not in text, bad
    assert "upload-artifact" not in text


def test_third_party_actions_are_pinned_to_a_commit_like_the_apply_workflow():
    for s in steps():
        if "uses" in s:
            assert re.search(r"@[0-9a-f]{40}$", s["uses"]), s["uses"]
    pinned_in_apply = set(re.findall(r"uses:\s*(\S+@[0-9a-f]{40})", INFRA_APPLY.read_text()))
    used = {s["uses"] for s in steps() if "uses" in s}
    assert used <= pinned_in_apply, "use only the actions and commits already reviewed in infra-apply"


def test_the_image_comes_from_the_manifest_by_digest_and_every_copy_is_checked():
    text = code()
    assert "infra/images.json" in text
    run = named("Copy the image")["run"]
    # Copies keep the digest and go from the pinned digest, never from a tag.
    assert "--preserve-digests" in run and '"$SOURCE@$DIGEST"' in run and '"$GHCR@$DIGEST"' in run
    assert ":latest" not in text and "@latest" not in text
    # Upstream and every destination are checked against the pinned digest, and a changed tag fails.
    assert run.count("digest_of") >= 3
    assert "Tags cannot change" in run
    for dest in ('"$AWS_REPO"', '"$AZURE_REPO"', '"$GCP_REPO"'):
        assert dest in run


def test_the_azure_registry_is_opened_for_this_run_only_and_closed_again_even_after_a_failure():
    opener, closer = named("Open the Azure registry"), named("Close the Azure registry")
    order = [s.get("name") for s in steps()]
    assert order.index("Azure (federated)") < order.index(opener["name"]) < order.index(named("Copy the image")["name"])
    assert steps()[-1]['name'] == closer['name']
    assert "always()" in closer["if"] and "steps.registry.outputs.ip" in closer["if"]
    # One host, from this runner, never a range, written to the output before the rule is added.
    assert '"$ip/32"' in opener["run"] and '"$RUNNER_IP/32"' in closer["run"]
    assert "0.0.0.0" not in opener["run"] + closer["run"]
    assert opener["run"].index("GITHUB_OUTPUT") < opener["run"].index("network-rule add")
    assert "--default-action Deny" in opener["run"]
    assert "--public-network-enabled false" in closer["run"]
    # Inputs reach the shell through env, never by expression inside a script.
    assert "${{" not in opener["run"] + closer["run"] + named("Copy the image")["run"]


def test_tokens_are_masked_and_the_ghcr_package_is_the_repositorys_own():
    run = named("Copy the image")["run"]
    assert run.count("::add-mask::") == 2  # the registry tokens
    assert 'GHCR="ghcr.io/${GITHUB_REPOSITORY,,}/$IMAGE_NAME"' in run
    assert named("Copy the image")["env"]["GITHUB_TOKEN"] == "${{ github.token }}"


def test_the_inputs_are_checked_before_anything_else_runs():
    first = named("Check the inputs")["run"]
    assert "^[a-z][a-z0-9-]{0,30}$" in first
    assert "image must be etcd, postgres or api" in first
    order = [s.get("name") or s.get("uses") for s in steps()]
    assert order.index(named("Check the inputs")["name"]) < order.index("AWS (federated)")


def test_it_publishes_one_of_five_named_images_and_nothing_else():
    inputs = load().get("on", load().get(True))["workflow_dispatch"]["inputs"]
    assert inputs["image"]["type"] == "choice" and inputs["image"]["options"] == ["etcd", "postgres", "api", "flatcar", "flatcar-aws", "flatcar-azure", "flatcar-gcp"]
    first = named("Check the inputs")["run"]
    # The layer and the output come from the choice, never from the input text.
    assert "etcd)     layer=registries; output=etcd_repositories" in first
    assert "postgres) layer=cell-first; output=postgres_repositories" in first
    assert 'output -json "$OUTPUT_NAME"' in named("Find the repositories")["run"]
    assert "${{" not in named("Find the repositories")["run"]


def test_postgres_comes_from_our_own_package_by_digest_and_is_not_copied_in_from_outside():
    first = named("Check the inputs")["run"]
    assert 'set(image) == {"source", "digest"}' in first
    assert '"ghcr.io/" + os.environ["GITHUB_REPOSITORY"].lower() + "/" + name' in first
    assert "api)      layer=cell-first; output=api_repositories" in first
    run = named("Copy the image")["run"]
    assert 'if [ "$IMAGE_NAME" = etcd ]; then' in run
    assert '[ "$SOURCE" = "$GHCR" ]' in run
    # The only copy from outside is etcd's; every destination copy is from our package by digest.
    assert run.count('copy "$SOURCE@$DIGEST" "$GHCR"') == 1



def test_public_log_guards_registry_addresses_are_masked_and_skopeo_is_quiet():
    find = named("Find the repositories")["run"]
    assert "::add-mask::" in find
    assert "> /dev/null 2>&1" in find and "2> /dev/null" in find, "tofu output never reaches the log"
    for line in named("Copy the image")["run"].replace("\\\n", " ").splitlines():
        if re.match(r"\s*(printf .*\| )?skopeo (login|copy)\b", line.strip()):
            assert line.rstrip().endswith("> /dev/null"), line


def flatcar_job():
    return load()["jobs"]["flatcar-release"]


def flatcar_step(prefix):
    return next(s for s in flatcar_job()["steps"] if s.get("name", "").startswith(prefix))


def test_the_flatcar_job_runs_only_for_its_choice_from_main_for_the_owner_after_approval():
    j = flatcar_job()
    assert "github.ref == 'refs/heads/main'" in j["if"]
    assert "github.actor == github.repository_owner" in j["if"]
    assert "inputs.image == 'flatcar'" in j["if"]
    assert j["environment"] == "infra-apply"


def test_the_flatcar_job_holds_no_cloud_credential_and_may_only_write_the_release():
    j = flatcar_job()
    assert j["permissions"] == {"contents": "write"}, "no id-token, no packages"
    text = yaml.safe_dump(j)
    assert "secrets." not in text
    for bad in ("aws-actions", "azure/login", "google-github-actions", "setup-opentofu", "TOFU_BACKEND_CONFIG"):
        assert bad not in text, bad
    assert j["env"] == {"GH_TOKEN": "${{ github.token }}"}
    assert all("persist-credentials" not in s.get("with", {}) or s["with"]["persist-credentials"] is False
               for s in j["steps"] if s.get("uses", "").startswith("actions/checkout"))


def test_the_flatcar_job_stops_unless_every_file_has_a_pinned_checksum_and_a_link_for_this_release():
    run = flatcar_step("Check the pin")["run"]
    assert "has no sha256 pinned" in run
    assert r"[0-9a-f]{64}" in run
    assert 'file["url"] == base + file["name"]' in run
    assert 'set(f["files"]) == {"aws", "azure", "gcp"}' in run


def test_the_flatcar_job_checks_every_download_before_anything_is_kept():
    names = [s.get("name") for s in flatcar_job()["steps"]]
    assert names.index(flatcar_step("Download")["name"]) < names.index(flatcar_step("Keep")["name"])
    run = flatcar_step("Download")["run"]
    assert "--proto '=https'" in run and "--tlsv1.2" in run
    assert "sha256sum --check --strict" in run
    assert "does not match the sha256 pinned" in run
    # The check is not allowed to be skipped or made to pass.
    assert "|| true" not in run and "--ignore-missing" not in run


def test_the_flatcar_job_never_replaces_a_kept_asset():
    run = flatcar_step("Keep")["run"]
    assert "--clobber" not in run and "gh release delete" not in run and "gh release edit" not in run
    assert 'gh release upload "$RELEASE_TAG" "$name"' in run
    assert "does not match the pinned sha256" in run, "an asset already there is compared, never overwritten"
    assert "--latest=false" in run
    assert 'RELEASE_TAG=flatcar-{f[\'version\']}' in flatcar_step("Check the pin")["run"]


def test_the_flatcar_job_takes_no_input_text_into_a_command():
    for s in flatcar_job()["steps"]:
        assert "inputs." not in s.get("run", ""), s["name"]


def aws_job():
    return load()["jobs"]["flatcar-aws-image"]


def aws_step(prefix):
    return next(s for s in aws_job()["steps"] if s.get("name", "").startswith(prefix))


def aws_names():
    return [s.get("name") for s in aws_job()["steps"]]


def test_the_aws_image_job_runs_only_for_its_choice_from_main_for_the_owner_after_approval():
    j = aws_job()
    assert "github.ref == 'refs/heads/main'" in j["if"]
    assert "github.actor == github.repository_owner" in j["if"]
    assert "inputs.image == 'flatcar-aws'" in j["if"]
    assert j["environment"] == "infra-apply"
    assert "inputs.image != 'flatcar-aws'" in job()["if"], "the registry job never runs for it"
    assert "flatcar-aws" in load().get("on", load().get(True))["workflow_dispatch"]["inputs"]["image"]["options"]


def test_the_aws_image_job_signs_in_to_aws_only_and_holds_no_package_or_other_cloud_right():
    j = aws_job()
    assert j["permissions"] == {"contents": "read", "id-token": "write"}
    text = yaml.safe_dump(j)
    for bad in ("azure/login", "google-github-actions", "AZURE_", "GCP_", "packages", "docker login", "skopeo"):
        assert bad not in text, bad
    assert set(re.findall(r"secrets\.(\w+)", text)) == {"AWS_ROLE_ARN", "TOFU_BACKEND_CONFIG"}


def test_the_aws_image_job_never_applies_replaces_or_deletes_anything_that_is_kept():
    run = "\n".join(s.get("run", "") for s in aws_job()["steps"])
    assert not re.search(r"\b(tofu|terraform)\s+(apply|destroy|import|refresh)\b", run)
    for bad in ("deregister-image", "delete-snapshot", "delete-bucket", "--clobber", "s3 rb", "put-bucket-policy"):
        assert bad not in run, bad
    # The only thing it removes is the one disk file it put in the bucket.
    assert re.findall(r"aws s3 rm \S+", run) == ['aws s3 rm "s3://$BUCKET/$KEY"']


def test_the_aws_image_job_checks_the_file_against_the_pin_before_anything_leaves_the_runner():
    names = aws_names()
    assert names.index(aws_step("Download")["name"]) < names.index(aws_step("Put the disk")["name"])
    assert names.index(aws_step("Put the disk")["name"]) < names.index(aws_step("Import")["name"])
    assert names.index(aws_step("Import")["name"]) < names.index(aws_step("Register")["name"])
    dl = aws_step("Download")["run"]
    assert "sha256sum --check --strict" in dl and "does not match the sha256 pinned" in dl
    assert "gh release download" in dl
    pin = aws_step("Check the inputs")["run"]
    assert r"[0-9a-f]{64}" in pin and "has no sha256 pinned" in pin


def test_the_aws_image_job_stops_if_the_ami_is_there_and_only_trusts_one_made_from_the_pinned_file():
    run = aws_step("Stop if the AMI")["run"]
    assert "flatcar_sha256" in run and 'have" = "$SHA256"' in run
    assert "was not made from the pinned file" in run
    assert "DONE=true" in run
    for step in ("Download", "Put the disk", "Import", "Register"):
        assert aws_step(step)["if"] == "env.DONE != 'true'"
    assert aws_step("Register")["run"].count("register-image") == 1
    assert "--imds-support v2.0" in aws_step("Register")["run"]


def test_the_aws_image_job_masks_the_bucket_and_keeps_aws_and_tofu_output_out_of_the_log():
    find = aws_step("Find the bucket")["run"]
    assert "::add-mask::" in find
    assert "> /dev/null 2>&1" in find and "2> /dev/null" in find
    for step in aws_job()["steps"]:
        for line in step.get("run", "").replace("\\\n", " ").splitlines():
            line = line.strip()
            if re.match(r"(aws s3 cp|aws s3 rm)\b", line):
                assert "> /dev/null" in line, line
    assert "${{" not in aws_step("Find the bucket")["run"]
    assert "inputs." not in "\n".join(s.get("run", "") for s in aws_job()["steps"])
