"""The runbook for making and trashing an environment (I-04f) sends a person only to things that
exist, and never tells them to run a command that changes a cloud account."""
import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
RUNBOOK = ROOT / "docs" / "runbooks" / "environment-lifecycle.md"
TEXT = RUNBOOK.read_text()
WORKFLOWS = ROOT / ".github" / "workflows"
TOKENS = re.findall(r"`([^`\n]+)`", TEXT)
BOLD = re.findall(r"\*\*`?([a-z][a-z0-9-]+)`?\*\*", TEXT)


def workflow_inputs(name: str) -> dict:
    wf = yaml.safe_load((WORKFLOWS / f"{name}.yml").read_text())
    return (wf.get(True) or wf["on"])["workflow_dispatch"].get("inputs", {})


def named_workflows() -> set[str]:
    names = {p.stem for p in WORKFLOWS.glob("*.yml") if "-" in p.stem}
    return {t for t in TOKENS + BOLD if t in names}


def test_it_names_the_workflows_a_person_dispatches_and_they_exist():
    assert {"infra-environment", "infra-apply", "publish-images"} <= named_workflows()
    for bold in BOLD:
        assert (WORKFLOWS / f"{bold}.yml").is_file() or bold in {"up", "down", "list", "once"}, bold


def test_every_input_it_sets_exists_and_every_value_is_one_the_input_accepts():
    # A value in backticks is a literal one, and is checked. "set to the image it names" is prose.
    sets = re.findall(r"`(\w+)` set to `([\w./-]+)`", TEXT)
    assert sets, "the runbook sets no inputs"
    # Two workflows can each have an input called "action", so a value passes if any workflow the
    # runbook names takes it.
    inputs = {}
    for name in sorted(named_workflows()):
        for key, spec in workflow_inputs(name).items():
            inputs.setdefault(key, []).append(spec.get("options"))
    for key, value in sets:
        if key.startswith("TF_VAR"):
            continue
        assert key in inputs, f"no workflow has an input called {key}"
        assert any(options is None or value in options for options in inputs[key]), f"{key} does not take {value}"


def test_the_actions_it_describes_are_the_actions_the_workflow_has():
    options = workflow_inputs("infra-environment")["action"]["options"]
    used = set(re.findall(r"`action` set to `(\w+)`", TEXT)) | set(re.findall(r"set `action` to `(\w+)`", TEXT))
    assert used == set(options)


def test_every_layer_and_step_it_names_is_in_a_lifecycle_file():
    layers = set()
    for f in (ROOT / "infra" / "envs").glob("*/lifecycle.json"):
        layers |= set(json.loads(f.read_text())["layers"])
    for layer in re.findall(r"`([a-z][a-z0-9-]+)` layer|layer `([a-z][a-z0-9-]+)`", TEXT):
        for name in layer:
            if name:
                assert name in layers, name


def test_every_path_it_names_exists_and_every_link_resolves():
    for token in TOKENS:
        if re.match(r"^(infra|scripts|docs|tests|\.github)/", token) and "<" not in token:
            assert (ROOT / token).exists(), token
    for target in re.findall(r"\]\(([^)#]+)(?:#[^)]*)?\)", TEXT):
        if not target.startswith("http"):
            assert (RUNBOOK.parent / target).resolve().exists(), target


def test_it_never_tells_a_person_to_run_a_command_that_changes_a_cloud_account():
    code = "\n".join(re.findall(r"```.*?```", TEXT, flags=re.S)) + "\n".join(t for t in TOKENS if " " in t)
    for bad in (r"\btofu\b", r"\baws\b", r"\baz\b", r"\bgcloud\b", r"\bterraform\b", r"\bkubectl\b"):
        assert not re.search(bad, code), bad
    assert not re.search(r"(?i)tofu (apply|destroy)", TEXT)


def test_it_separates_the_once_per_account_steps_from_each_environment_and_ends_with_the_check():
    headings = re.findall(r"(?m)^## (.+)$", TEXT)
    assert headings == [
        "What is done once for the account",
        "What is done for each environment",
        "Trashing it",
        "Checking that nothing is left",
    ]


def test_it_covers_every_step_in_the_lifecycle_file_and_the_confirmation_and_the_check():
    life = json.loads((ROOT / "infra" / "envs" / "europe" / "lifecycle.json").read_text())
    for step in life["steps"]:
        if step["by"] == "workflow":
            assert step["workflow"] in TEXT and f"`image` set to" in TEXT
    for needle in ("`confirm` set to", "leftovers", "Nothing is left in what was checked", "TF_VAR_create_database_role", "TF_VAR_migrate_database", "once"):
        assert needle in TEXT, needle


def test_it_is_listed_in_the_runbook_index_and_follows_the_house_style():
    assert "environment-lifecycle.md" in (ROOT / "docs" / "runbooks" / "README.md").read_text()
    assert "the business" not in TEXT.lower()
    assert "—" not in TEXT and "–" not in TEXT
