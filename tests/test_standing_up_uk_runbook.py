"""The runbook for standing up the UK environment (I-07)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNBOOK = (ROOT / "docs" / "runbooks" / "standing-up-uk.md").read_text()
UK = ROOT / "infra" / "envs" / "uk"

# The made-up values the runbook is allowed to show. Anything else that looks like an identifier,
# a key or a token fails the test, because the repository is public.
FAKE_ACCOUNT = "123456789012"
FAKE_GUID = re.compile(r"^00000000-0000-0000-0000-00000000000[0-9]$")
FAKE_HEX = {
    "3f9a1c7e5b2d48a60c1e9f73ab5d2e8c41f7a0b69d3c5e12",  # a made-up pre-shared key
    "0123456789abcdef0123456789abcdef",  # a made-up Cloudflare account id
    "fedcba9876543210fedcba9876543210",  # a made-up Cloudflare zone id
}


def test_the_runbook_is_listed_in_the_index():
    assert "standing-up-uk.md" in (ROOT / "docs" / "runbooks" / "README.md").read_text()


def test_every_example_value_is_made_up():
    for guid in re.findall(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b", RUNBOOK):
        assert FAKE_GUID.match(guid), f"{guid} looks like a real id"
    for number in re.findall(r"(?<![0-9a-zA-Z-])[0-9]{12}(?![0-9a-zA-Z-])", RUNBOOK):
        assert number == FAKE_ACCOUNT, f"{number} looks like a real account number"
    for run in re.findall(r"\b[0-9a-f]{32,}\b", RUNBOOK):
        assert run in FAKE_HEX, f"{run[:8]}... looks like a real key or digest"
    for pattern in [
        r"AKIA[0-9A-Z]{16}",
        r"gh[pousr]_[A-Za-z0-9]{20,}",
        r"-----BEGIN",
        r"AAAAC3NzaC1lZDI1NTE5AAAAI(?!ExampleExample)",
    ]:
        assert not re.search(pattern, RUNBOOK), pattern
    for email in re.findall(r"[\w.+-]+@[\w.-]+", RUNBOOK):
        assert email.endswith(("@example.com", ".iam.gserviceaccount.com")), email


def test_it_names_every_input_a_uk_layer_requires():
    missing = []
    for tf in UK.glob("*/variables.tf"):
        for m in re.finditer(r'variable "(\w+)" \{(.*?)\n\}', tf.read_text(), re.S):
            if not re.search(r"^\s*default\s*=", m.group(2), re.M) and f"TF_VAR_{m.group(1)}" not in RUNBOOK:
                missing.append(f"{tf.parent.name}.{m.group(1)}")
    assert not missing, f"the runbook leaves out: {missing}"


def test_it_follows_the_house_style():
    assert "the business" not in RUNBOOK.lower()
    # Every workflow it dispatches exists.
    for workflow in set(re.findall(r"gh workflow run ([\w-]+\.yml)", RUNBOOK)):
        assert (ROOT / ".github" / "workflows" / workflow).exists(), workflow
    # Every script it runs exists.
    for script in set(re.findall(r"(?<![\w/])(scripts/[\w./-]+\.(?:sh|py))", RUNBOOK)):
        assert (ROOT / script).exists(), script
