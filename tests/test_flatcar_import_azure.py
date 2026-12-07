"""I-01sc: what the Azure import of the pinned Flatcar release needs, what its job may do, and who
uses the result.

These read the OpenTofu files and the workflow as text. They do not run tofu or Azure.
"""

import hashlib
import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
REGISTRIES = ROOT / "infra" / "envs" / "uk" / "registries"
TF = (REGISTRIES / "flatcar_import_azure.tf").read_text()
WORKFLOW = ROOT / ".github" / "workflows" / "publish-images.yml"
LAYERS = ["control-plane", "api", "cells"]


def job():
    return yaml.safe_load(WORKFLOW.read_text())["jobs"]["flatcar-azure-image"]


def step(prefix):
    return next(s for s in job()["steps"] if s.get("name", "").startswith(prefix))


def names():
    return [s.get("name") for s in job()["steps"]]


def runs():
    return "\n".join(s.get("run", "") for s in job()["steps"])


# --- the storage account -------------------------------------------------------------------------


def test_the_storage_account_is_private_keyless_encrypted_twice_and_tls_only():
    acct = re.search(r'(?ms)^resource "azurerm_storage_account" "flatcar_import" \{.*?^\}', TF).group(0)
    for line in (
        "allow_nested_items_to_be_public   = false",
        "shared_access_key_enabled         = false",
        "https_traffic_only_enabled        = true",
        'min_tls_version                   = "TLS1_2"',
        "infrastructure_encryption_enabled = true",
        "cross_tenant_replication_enabled  = false",
    ):
        assert line in acct, line
    # Nothing anywhere makes it more open.
    for bad in ("shared_access_key_enabled         = true", "allow_nested_items_to_be_public   = true", "public-read", "container_access_type = \"blob\"", "container_access_type = \"container\""):
        assert bad not in TF, bad
    assert 'container_access_type = "private"' in TF


def test_the_account_and_group_are_in_the_geos_region_and_named_so_the_workflow_can_find_them():
    assert "location = module.regions.azure[0]" in TF
    assert 'flatcar_azure_rg      = "ledger-${local.geo}-images"' in TF
    assert 'flatcar_azure_account = "lgflatcar${substr(sha256(var.azure_subscription_id), 0, 10)}"' in TF
    # 3 to 24 lower-case letters and digits, whatever the subscription.
    sub = "00000000-0000-0000-0000-000000000000"
    name = "lgflatcar" + hashlib.sha256(sub.encode()).hexdigest()[:10]
    assert re.fullmatch(r"[a-z0-9]{3,24}", name)
    assert 'component = "flatcar-import"' in TF


def test_the_layer_holds_no_key_secret_or_role_for_it_and_prints_nothing_private():
    for bad in ("azurerm_key_vault", "azurerm_role_assignment", "azurerm_role_definition", "primary_access_key", "connection_string", "sas"):
        assert bad not in TF, bad
    out = (REGISTRIES / "outputs.tf").read_text()
    m = re.search(r'(?ms)^output "flatcar_import_azure" \{.*?^\}', out).group(0)
    for want in ("azurerm_resource_group.flatcar_images.name", "azurerm_storage_account.flatcar_import.name", "azurerm_storage_container.flatcar_import.name"):
        assert want in m, want
    assert "sensitive" not in m
    # The AWS output the other job reads is unchanged.
    assert 'output "flatcar_import"' in out


def test_the_registries_layer_pins_the_azure_provider_and_asks_for_the_subscription_only():
    assert 'source  = "hashicorp/azurerm"' in (REGISTRIES / "versions.tf").read_text()
    assert 'variable "azure_subscription_id"' in (REGISTRIES / "variables.tf").read_text()
    main = (REGISTRIES / "main.tf").read_text()
    assert "resource_provider_registrations = \"none\"" in main
    assert "prevent_deletion_if_contains_resources = !local.disposable" in main


# --- the workflow job ----------------------------------------------------------------------------


def test_the_job_runs_only_for_its_choice_from_main_for_the_owner_after_approval():
    j = job()
    assert "github.ref == 'refs/heads/main'" in j["if"]
    assert "github.actor == github.repository_owner" in j["if"]
    assert "inputs.image == 'flatcar-azure'" in j["if"]
    assert j["environment"] == "infra-apply"
    wf = yaml.safe_load(WORKFLOW.read_text())
    assert "inputs.image != 'flatcar-azure'" in wf["jobs"]["publish"]["if"], "the registry job never runs for it"
    assert wf.get("on", wf.get(True))["workflow_dispatch"]["inputs"]["image"]["options"][-1] == "flatcar-azure"


def test_the_job_signs_in_to_azure_only_and_holds_no_package_aws_or_google_right():
    j = job()
    assert j["permissions"] == {"contents": "read", "id-token": "write"}
    text = yaml.safe_dump(j)
    for bad in ("aws-actions", "google-github-actions", "AWS_", "GCP_", "packages", "docker login", "skopeo", "TOFU_BACKEND_CONFIG", "tofu "):
        assert bad not in text, bad
    assert set(re.findall(r"secrets\.(\w+)", text)) == {"AZURE_CLIENT_ID", "AZURE_TENANT_ID", "AZURE_SUBSCRIPTION_ID"}
    assert step("Azure")["uses"].startswith("azure/login@") and re.search(r"@[0-9a-f]{40} ", step("Azure")["uses"] + " ")


def test_the_job_never_applies_replaces_or_deletes_what_is_kept():
    run = runs()
    assert not re.search(r"\b(tofu|terraform)\s+(apply|destroy|import|refresh)\b", run)
    for bad in ("az image delete", "az group delete", "az storage account delete", "az storage container delete", "--clobber", "az role", "az ad ", "keys list", "--account-key", "--connection-string"):
        assert bad not in run, bad
    # It removes the temporary disk and its own blob, and nothing else.
    assert re.findall(r"az disk delete [^\n]*", run) and all('--name "$TEMP_DISK"' in l for l in re.findall(r"az disk delete [^\n]*", run))
    assert len(re.findall(r"az storage blob delete", run)) == 1 and '--name "$BLOB"' in run
    assert step("Take the disk")["if"].startswith("always()")


def test_the_job_checks_the_file_against_the_pin_before_anything_leaves_the_runner_and_never_uses_keys():
    n = names()
    assert n.index(step("Download")["name"]) < n.index(step("Put the VHD")["name"]) < n.index(step("Make a managed disk")["name"]) < n.index(step("Make the managed image")["name"])
    dl = step("Download")["run"]
    assert "sha256sum --check --strict" in dl and "does not match the sha256 pinned" in dl and "gh release download" in dl
    pin = step("Check the inputs")["run"]
    assert r"[0-9a-f]{64}" in pin and "has no sha256 pinned" in pin
    up = step("Put the VHD")["run"]
    assert "--auth-mode login" in up and "--type page" in up
    # Every call to blob storage signs in with Entra, none with a key.
    for line in re.findall(r"az storage blob [^\n]*(?:\\\n[^\n]*)*", runs()):
        assert "--auth-mode login" in line, line


def test_the_job_refuses_an_account_that_is_not_the_private_import_account_or_a_non_uk_group():
    s = step("Find the storage account")["run"]
    for want in ('assert a["tag"] == "flatcar-import"', 'assert a["pub"] is False', 'assert a["key"] is False', 'a["tls"] == "TLS1_2"', "^uk[a-z]+$"):
        assert want in s, want
    # The account's name is worked out the way the layer does it.
    assert "lgflatcar$(printf '%s' \"$SUBSCRIPTION\" | sha256sum | cut -c1-10)" in s


def test_the_job_masks_the_subscription_the_account_and_the_read_link_and_drops_azures_output():
    assert 'echo "::add-mask::$SUBSCRIPTION"' in step("Check the inputs")["run"]
    assert 'echo "::add-mask::$account"' in step("Find the storage account")["run"]
    disk = step("Make a managed disk")["run"]
    assert 'echo "::add-mask::$url"' in disk and "--permissions r" in disk and "--https-only" in disk and "--as-user" in disk
    assert disk.index("::add-mask::$url") < disk.index("az disk create")
    # Every Azure CLI call has its output dropped or sent to a file, so the log holds counts only.
    script = runs().replace("\\\n", " ")
    calls = [l for l in script.splitlines() if re.search(r"(^|\$\()\s*az ", l.strip())]
    assert len(calls) >= 8
    for line in calls:
        assert "/dev/null" in line or "> \"$RUNNER_TEMP" in line, line


def test_the_job_makes_an_image_named_and_tagged_as_the_layers_expect_and_never_replaces_one():
    img = step("Make the managed image")["run"]
    assert '--name "$IMAGE_NAME"' in img and "flatcar_sha256=$SHA256" in img and "--os-type Linux" in img
    pin = step("Check the inputs")["run"]
    assert "IMAGE_NAME=ledger-flatcar-{f['channel']}-{f['version']}" in pin
    assert "GROUP=ledger-{geo}-images" in pin
    check = step("Stop if the image")["run"]
    assert "was not made from the pinned file" in check and "DONE=true" in check
    for later in ("Download", "Put the VHD", "Make a managed disk", "Make the managed image"):
        assert step(later)["if"] == "env.DONE != 'true'", later


def test_the_image_is_generation_one_everywhere_so_the_disk_and_image_agree():
    gens = set(re.findall(r"--hyper-v-generation (V\d)", runs()))
    assert gens == {"V1"}


# --- the layers ----------------------------------------------------------------------------------


def test_each_azure_layer_uses_the_image_this_subscription_made_and_takes_no_image_secret():
    for layer in LAYERS:
        d = ROOT / "infra" / "envs" / "uk" / layer
        main = (d / "main.tf").read_text()
        img = re.search(r'(?ms)^data "azurerm_image" "flatcar" \{.*?^\}', main).group(0)
        assert 'name                = "ledger-flatcar-${local.flatcar.channel}-${local.flatcar.version}"' in img, layer
        assert 'resource_group_name = "ledger-${local.geo}-images"' in img, layer
        everything = "\n".join(p.read_text() for p in d.glob("*.tf"))
        assert "azure_flatcar_image_id" not in everything, layer
        assert "data.azurerm_image.flatcar.id" in everything, layer


def test_the_names_the_layers_look_up_are_the_ones_the_workflow_and_registries_layer_make():
    assert 'ledger-${local.geo}-images' in TF
    wf = WORKFLOW.read_text()
    assert "IMAGE_NAME=ledger-flatcar-{f['channel']}-{f['version']}" in wf
    manifest = json.load(open(ROOT / "infra" / "images.json"))["flatcar"]
    assert re.fullmatch(r"flatcar_production_azure_image\.vhd\.bz2", manifest["files"]["azure"]["name"])
    assert re.fullmatch(r"[0-9a-f]{64}", manifest["files"]["azure"]["sha256"])
