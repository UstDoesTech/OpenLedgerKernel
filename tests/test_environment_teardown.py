"""A disposable environment can be destroyed and made again at once (I-04b).

Nothing here runs OpenTofu. These tests read the code and check that every setting that would keep
a name or block a destroy is tied to the environment's `disposable` flag (lifecycle.json, I-04a),
and that with the flag false each keeps its old value.
"""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INFRA = ROOT / "infra"
ENV = INFRA / "envs" / "uk"
TF = sorted(p for p in INFRA.rglob("*.tf") if ".terraform" not in p.parts)

# Resource types that keep a name, or a record, after they are destroyed. A new one in the code
# fails the inventory test until someone says how a disposable environment handles it.
HANDLED = {
    "aws_secretsmanager_secret": "recovery_window_in_days",
    "aws_kms_key": "deletion_window_in_days",
    "aws_ecr_repository": "force_delete",
    "aws_rds_cluster": "skip_final_snapshot",
    "azurerm_key_vault": "purge_protection_enabled",
    "azurerm_key_vault_key": "provider purge flags",
    "azurerm_key_vault_secret": "provider purge flags",
    "google_kms_key_ring": "a new name for each generation",
    "google_kms_crypto_key": "a pair, one without prevent_destroy",
    "google_sql_database_instance": "name_suffix",
}


def text(path: Path) -> str:
    return path.read_text()


def resources(path: Path):
    for m in re.finditer(r'^resource "([a-z0-9_]+)" "([a-z0-9_]+)"', text(path), flags=re.M):
        yield m.group(1), m.group(2)


def test_every_name_keeping_resource_is_known():
    kept = {}
    for tf in TF:
        for kind, name in resources(tf):
            if kind in HANDLED:
                kept.setdefault(kind, []).append(f"{tf.relative_to(INFRA)}:{name}")
    # The inventory is not stale either: each handled type is still used somewhere.
    assert set(kept) == set(HANDLED), set(HANDLED) ^ set(kept)


@pytest.mark.parametrize("tf", TF, ids=lambda p: str(p.relative_to(INFRA)))
def test_secret_recovery_windows_follow_the_flag(tf):
    for window in re.findall(r"recovery_window_in_days\s*=\s*(.+)", text(tf)):
        assert re.fullmatch(r"(var|local)\.disposable \? 0 : (7|30)", window.strip()), window


@pytest.mark.parametrize("tf", TF, ids=lambda p: str(p.relative_to(INFRA)))
def test_key_deletion_waits_follow_the_flag(tf):
    for window in re.findall(r"deletion_window_in_days\s*=\s*(.+)", text(tf)):
        assert window.strip() == "local.disposable ? 7 : 30", window


@pytest.mark.parametrize("tf", TF, ids=lambda p: str(p.relative_to(INFRA)))
def test_every_ecr_repository_empties_itself_only_when_disposable(tf):
    body = text(tf)
    n = len(re.findall(r'resource "aws_ecr_repository"', body))
    assert len(re.findall(r"force_delete\s*=\s*local\.disposable\b", body)) == n


def test_the_key_vault_is_always_purge_protected_and_waits_less_only_when_disposable():
    body = text(ENV / "private-access" / "registries.tf")
    assert re.search(r"purge_protection_enabled\s*=\s*true\b", body), "a customer-managed key needs a purge-protected vault (I-01wd)"
    assert "soft_delete_retention_days = local.disposable ? 7 : 90" in body


@pytest.mark.parametrize("layer", ["private-access", "cell-first", "control-plane", "cells", "api"])
def test_layers_that_keep_things_in_a_vault_never_purge_it_and_recover_it_on_the_next_up(layer):
    # The vault is purge-protected, so a purge would fail. Down soft-deletes, and Up recovers by name.
    body = text(ENV / layer / "main.tf")
    for flag in ["purge_soft_delete_on_destroy", "purge_soft_deleted_keys_on_destroy", "purge_soft_deleted_secrets_on_destroy"]:
        assert re.search(rf"{flag}\s*=\s*false\b", body), f"{layer} lacks {flag} = false"
    for flag in ["recover_soft_deleted_key_vaults", "recover_soft_deleted_keys", "recover_soft_deleted_secrets"]:
        assert re.search(rf"{flag}\s*=\s*true\b", body), f"{layer} lacks {flag} = true"


@pytest.mark.parametrize("tf", TF, ids=lambda p: str(p.relative_to(INFRA)))
def test_prevent_destroy_is_only_on_a_resource_that_a_disposable_environment_does_not_make(tf):
    body = text(tf)
    for block in re.split(r"(?m)^resource ", body)[1:]:
        if re.search(r"prevent_destroy\s*=\s*true", block):
            assert re.search(r"count\s*=\s*local\.disposable \? 0 : 1", block), block.splitlines()[0]


@pytest.mark.parametrize("name", ["control_plane", "cell"])
def test_each_google_key_has_one_twin_without_protection(name):
    layer = "control-plane" if name == "control_plane" else "cell-first"
    body = text(ENV / layer / "keys.tf")
    twin = f'resource "google_kms_crypto_key" "{name}_disposable"'
    assert twin in body
    block = body.split(twin)[1].split("\nresource ")[0].split("\nlocals")[0]
    assert "prevent_destroy" not in block and "count = local.disposable ? 1 : 0" in block
    assert f"moved {{\n  from = google_kms_crypto_key.{name}\n  to   = google_kms_crypto_key.{name}[0]" in body


def test_the_google_key_ring_name_changes_only_for_a_disposable_environment():
    for layer, plain in [("control-plane", "local.name"), ("cell-first", "local.hyphen")]:
        body = text(ENV / layer / "keys.tf")
        assert re.search(rf'name\s*=\s*local\.disposable \? "\$\{{{re.escape(plain)}\}}-\$\{{terraform_data\.gcp_generation\[0\]\.output\}}" : {re.escape(plain)}\b', body)


def test_database_protection_and_the_last_snapshot_follow_the_flag():
    body = text(INFRA / "modules" / "postgres" / "main.tf")
    assert body.count("var.deletion_protection && !var.disposable") == 3
    assert "deletion_protection   = var.deletion_protection\n" not in body
    assert "skip_final_snapshot   = var.disposable" in body
    managed = text(INFRA / "modules" / "postgres" / "aws-managed" / "main.tf")
    assert 'final_snapshot_identifier = var.skip_final_snapshot ? null : "${var.name}-final"' in managed


def test_the_cloud_sql_name_gets_a_suffix_only_when_disposable():
    assert 'name                = "${var.name}${var.name_suffix}"' in text(INFRA / "modules" / "postgres" / "gcp-managed" / "main.tf")
    cells = text(ENV / "cells" / "disposable.tf")
    assert 'generation = local.disposable ? "-${terraform_data.generation[0].output}" : ""' in cells


@pytest.mark.parametrize("module", ["postgres", "postgres/aws-self-hosted", "api/aws", "control-plane", "control-plane/aws-members"])
def test_a_module_that_takes_the_flag_defaults_it_to_false(module):
    body = text(INFRA / "modules" / module / "variables.tf")
    block = body.split('variable "disposable"')[1].split("\n}")[0]
    assert "default     = false" in block


@pytest.mark.parametrize("layer", ["private-access", "registries", "control-plane", "cell-first", "cells", "api", "authority"])
def test_the_flag_comes_only_from_the_lifecycle_file(layer):
    body = text(ENV / layer / "disposable.tf")
    assert 'jsondecode(file("${path.module}/../lifecycle.json")).disposable' in body
    assert not list((ENV / layer).glob("*.tfvars"))
    assert 'variable "disposable"' not in "".join(text(p) for p in (ENV / layer).glob("*.tf"))


def test_every_layer_that_uses_the_flag_defines_it():
    for layer in sorted(p for p in ENV.iterdir() if p.is_dir()):
        used = any("local.disposable" in text(p) for p in layer.glob("*.tf") if p.name != "disposable.tf")
        if used:
            assert (layer / "disposable.tf").is_file(), layer.name
