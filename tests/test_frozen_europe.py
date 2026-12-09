"""The old Europe estate is torn down with a frozen copy of the code that made it.

infra/envs/europe holds the layers as they were before the environment moved to the UK geography,
with the modules and data files they read copied to infra/frozen-europe. It can only be destroyed.
These tests read the files as text. They do not run tofu.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EUROPE = ROOT / "infra" / "envs" / "europe"
FROZEN = ROOT / "infra" / "frozen-europe"
SCRIPTS = ROOT / "scripts"


def life():
    return json.loads((EUROPE / "lifecycle.json").read_text())


def test_the_environment_is_in_the_europe_geo_disposable_and_destroy_only():
    assert json.loads((EUROPE / "deployment.json").read_text()) == {"geo": "europe"}
    assert life()["destroy_only"] is True and life()["disposable"] is True
    for layer in life()["layers"]:
        assert (EUROPE / layer).is_dir(), layer


def test_every_layer_reads_its_modules_and_data_from_the_frozen_copy_and_nothing_live():
    for tf in EUROPE.rglob("*.tf"):
        text = tf.read_text()
        assert not re.search(r'"\.\./\.\./\.\./modules/', text), tf
        for m in re.finditer(r'source\s*=\s*"(\.\./[^"]+)"', text):
            target = (tf.parent / m.group(1)).resolve()
            assert FROZEN in target.parents and target.is_dir(), (tf, m.group(1))
        for m in re.finditer(r'\$\{path\.module\}/(\.\./\.\./\.\./[a-z_-]+\.json)', text):
            target = (tf.parent / m.group(1)).resolve()
            assert target.parent == FROZEN, (tf, m.group(1))
            assert target.is_file(), (tf, m.group(1))


def test_the_state_keys_are_the_old_ones_so_the_destroy_finds_the_old_state():
    # The workflow keeps state at <env>/<layer>. A layer that reads another's state names the geo,
    # which is europe here, so every read points at the old keys.
    for tf in EUROPE.rglob("*.tf"):
        for m in re.finditer(r'key\s*=\s*"([^"]*)"', tf.read_text()):
            assert m.group(1).startswith("${local.geo}/"), (tf, m.group(1))


def test_nothing_in_the_live_tree_reads_the_frozen_copy():
    for tf in list((ROOT / "infra" / "envs" / "uk").rglob("*.tf")) + list((ROOT / "infra" / "modules").rglob("*.tf")):
        assert "frozen-europe" not in tf.read_text(), tf
    for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
        assert "frozen-europe" not in wf.read_text(), wf


def test_the_image_id_the_old_azure_layers_asked_for_has_a_default_because_destroying_does_not_use_it():
    for layer in ("control-plane", "api", "cells"):
        text = (EUROPE / layer / "variables.tf").read_text()
        block = re.search(r'(?ms)^variable "azure_flatcar_image_id" \{.*?^\}', text).group(0)
        assert 'default     = ""' in block, layer


def test_the_sequence_will_tear_it_down_but_never_stand_it_up():
    down = subprocess.run([sys.executable, str(SCRIPTS / "environment_sequence.py"), "--down", "europe"], capture_output=True, text=True, cwd=ROOT)
    assert down.returncode == 0
    assert [l.split()[1] for l in down.stdout.splitlines()] == list(reversed(life()["layers"]))
    for args in (["europe"], ["--summary", "europe"]):
        up = subprocess.run([sys.executable, str(SCRIPTS / "environment_sequence.py"), *args], capture_output=True, text=True, cwd=ROOT)
        assert up.returncode == 1 and "can only be torn down" in up.stdout
    # The live environment is unaffected.
    assert subprocess.run([sys.executable, str(SCRIPTS / "environment_sequence.py"), "uk"], capture_output=True, text=True, cwd=ROOT).returncode == 0


def test_infra_apply_is_left_open_for_bringing_protections_into_line_and_is_not_changed():
    # Down tells a person to run Up when a layer's state no longer matches its code. Up is refused for
    # this environment, so infra-apply (which shows each plan to a person first) is the way to do it.
    text = (ROOT / ".github" / "workflows" / "infra-apply.yml").read_text()
    assert "destroy_only" not in text


def test_the_region_guard_passes_for_the_frozen_environment():
    r = subprocess.run([sys.executable, str(SCRIPTS / "check_uk_regions.py"), "infra/envs/europe"], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_frozen_google_keys_keep_the_old_names_and_have_no_protection_so_the_destroy_can_run():
    for layer in ("cell-first", "control-plane"):
        text = (EUROPE / layer / "keys.tf").read_text()
        assert "prevent_destroy" not in text, layer
        assert re.search(r"locals \{\n  gcp_disposable = false\n\}", text), layer
        google = text[text.index("gcp_disposable = false"):text.index("gcp_key_id")]
        assert "local.disposable" not in google, layer
        assert "local.gcp_disposable ? 0 : 1" in text and "local.gcp_disposable ? 1 : 0" in text, layer


def test_no_frozen_layer_protects_anything_from_destroy():
    for tf in list(EUROPE.rglob("*.tf")) + list(FROZEN.rglob("*.tf")):
        assert "prevent_destroy = true" not in tf.read_text(), tf


def test_the_frozen_key_vault_matches_the_old_estate_and_is_never_purged():
    tf = (EUROPE / "private-access" / "registries.tf").read_text()
    vault = tf[tf.index('resource "azurerm_key_vault" "this"'):]
    assert re.search(r"purge_protection_enabled\s+= true\n", vault)
    assert re.search(r"soft_delete_retention_days\s+= 90\n", vault)
    assert "local.disposable" not in vault
    main = (EUROPE / "private-access" / "main.tf").read_text()
    features = main[main.index("key_vault {"):main.index("subscription_id")]
    assert features.count("= false") == 3 and "local.disposable" not in features
