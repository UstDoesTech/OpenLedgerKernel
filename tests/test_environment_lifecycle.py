"""The lifecycle file of each environment (I-04a).

infra/envs/<env>/lifecycle.json lists the layers in apply order and the steps that are not
OpenTofu. The Up and Down workflows read it. Destroy order is the reverse, so it is not stored.
These tests keep it in step with the layers on disk, their state reads and the two documents
that also give the order.
"""
import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
ENVS = ROOT / "infra" / "envs"
ENV_DIRS = sorted(p for p in ENVS.iterdir() if p.is_dir())


def load(env: Path) -> dict:
    return json.loads((env / "lifecycle.json").read_text())


def layers_on_disk(env: Path) -> set[str]:
    return {p.parent.name for p in env.glob("*/main.tf")}


def state_reads(layer: Path) -> set[str]:
    found = set()
    for tf in layer.glob("*.tf"):
        found |= set(re.findall(r'key\s*=\s*"\$\{local\.geo\}/([a-z0-9-]+)"', tf.read_text()))
    return found


def ids(p: Path) -> str:
    return p.name


@pytest.mark.parametrize("env", ENV_DIRS, ids=ids)
def test_every_environment_has_a_lifecycle_file(env):
    assert (env / "lifecycle.json").is_file(), f"{env.name} has no lifecycle.json"


@pytest.mark.parametrize("env", ENV_DIRS, ids=ids)
def test_the_file_lists_each_layer_once_and_only_real_layers(env):
    layers = load(env)["layers"]
    assert len(layers) == len(set(layers)), "a layer is listed twice"
    assert set(layers) == layers_on_disk(env)


@pytest.mark.parametrize("env", ENV_DIRS, ids=ids)
def test_no_layer_reads_the_state_of_one_that_comes_after_it(env):
    layers = load(env)["layers"]
    for position, name in enumerate(layers):
        for read in state_reads(env / name):
            assert read in layers, f"{name} reads {read}, which is not a layer"
            assert layers.index(read) < position, f"{name} reads {read}, which comes after it"


@pytest.mark.parametrize("env", ENV_DIRS, ids=ids)
def test_destroy_order_is_not_written_down(env):
    data = load(env)
    # destroy_only marks a frozen environment that can only be torn down. It is the one optional key.
    optional = {"destroy_only"} if "destroy_only" in data else set()
    assert set(data) == {"disposable", "layers", "steps"} | optional, "unknown key (destroy order is the reverse of layers)"
    assert all(data[k] is True for k in optional), "destroy_only is true or absent"
    assert isinstance(data["disposable"], bool)


@pytest.mark.parametrize("env", ENV_DIRS, ids=ids)
def test_each_step_sits_after_a_real_layer_and_names_a_real_workflow_and_image(env):
    data = load(env)
    images = json.loads((ROOT / "infra" / "images.json").read_text())
    seen = set()
    for step in data["steps"]:
        assert step["id"] not in seen, f"step {step['id']} is listed twice"
        seen.add(step["id"])
        assert step["after"] in data["layers"], step
        assert step["by"] in {"person", "workflow", "boot"}, step
        if step["by"] == "workflow":
            assert (ROOT / ".github" / "workflows" / f"{step['workflow']}.yml").is_file(), step
            image = step["inputs"].get("image")
            # A container image is in images.json with a digest. A Flatcar file is imported by an image
            # input of publish-images that names its cloud, and the manifest pins that cloud's file.
            if image in {"flatcar", "flatcar-aws", "flatcar-azure", "flatcar-gcp"}:
                assert "flatcar" in images, f"{step['id']} names an image that images.json lacks"
            else:
                assert image in images, f"{step['id']} names an image that images.json lacks"
            wf = yaml.safe_load((ROOT / ".github" / "workflows" / f"{step['workflow']}.yml").read_text())
            options = wf.get("on", wf.get(True))["workflow_dispatch"]["inputs"]["image"]["options"]
            assert image in options, f"{step['id']} names an image the workflow cannot publish"
        else:
            assert step.get("what"), f"{step['id']} says nothing about what it does"


@pytest.mark.parametrize("env", ENV_DIRS, ids=ids)
def test_a_step_that_needs_an_earlier_layer_comes_after_it(env):
    """The images are published after the layer that makes the registry and before the layer that pulls."""
    data = load(env)
    if data.get("destroy_only"):
        pytest.skip("a frozen environment is only torn down, so its steps are never run")
    layers = data["layers"]
    after = {s["id"]: layers.index(s["after"]) for s in data["steps"]}
    assert after["publish-etcd"] >= layers.index("registries")
    assert after["publish-etcd"] < layers.index("control-plane")
    assert after["publish-postgres"] >= layers.index("cell-first")
    assert after["publish-postgres"] < layers.index("cells")
    assert after["publish-api"] >= layers.index("cell-first")
    assert after["publish-api"] < layers.index("api")
    # Flatcar: the release, then the three imports, once the registries layer has made what they need
    # and before any layer that starts a machine looks the image up.
    for step_id in ("publish-flatcar", "import-flatcar-aws", "import-flatcar-azure", "import-flatcar-gcp"):
        assert after[step_id] >= layers.index("registries"), step_id
        assert after[step_id] < layers.index("control-plane"), step_id


@pytest.mark.parametrize("env", ENV_DIRS, ids=ids)
def test_the_readme_and_the_infrastructure_guide_give_the_same_order(env):
    if load(env).get("destroy_only"):
        pytest.skip("the guides give the live environment's order, not a frozen one's")
    layers = load(env)["layers"]
    readme = (ENVS / "README.md").read_text()
    # The unmarked line is the first environment's (uk). Another environment has its own, marked "(europe)".
    prefix = "Apply order:" if env.name == "uk" else f"Apply order ({env.name}):"
    line = next((l for l in readme.splitlines() if l.startswith(prefix)), None)
    assert line, f"infra/envs/README.md has no '{prefix}' line"
    listed = line.split(".", 1)[0]
    assert re.findall(r"`([a-z0-9-]+)`", listed) == layers
    if env.name != "uk":
        return

    guide = (ROOT / "docs" / "infrastructure.md").read_text()
    numbered = re.findall(r"^\d+\. `([a-z0-9-]+)`$", guide, flags=re.M)
    assert numbered == layers
