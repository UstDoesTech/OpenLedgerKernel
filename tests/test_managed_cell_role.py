"""K-24ca: the pieces of the managed cell's application role that Python can hold. The statements
themselves are proven against a real node in crates/pki/tests/application_role.rs."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = (ROOT / "crates" / "api" / "src" / "application_role.rs").read_text()
DOC = (ROOT / "docs" / "credentialed-workflows.md").read_text()
MAIN = (ROOT / "crates" / "pki" / "src" / "main.rs").read_text()


def code(text: str) -> str:
    return "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("//"))


def test_the_role_is_made_with_no_password_and_no_powers():
    body = code(SRC)
    assert "nosuperuser nocreatedb nocreaterole noinherit" in body
    assert "nobypassrls noreplication" in body and "password null" in body
    # The only password the module names is the one it clears.
    assert not re.search(r"password\s+'", body)


def test_the_role_is_tied_to_the_identity_and_owns_only_the_ledger_schema():
    body = code(SRC)
    assert 'grant rds_iam to' in body
    assert 'create schema if not exists' in body and 'alter schema' in body and "owner to" in body
    assert "grant all" not in body.lower() and "superuser;" not in body


def test_the_step_is_a_command_a_person_runs_and_no_workflow_calls_it_yet():
    assert 'Some("managed-role")' in MAIN
    for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
        assert "managed-role" not in wf.read_text(), wf.name


def test_the_doc_describes_it_in_the_files_that_exist():
    section = DOC.split("### 7. The application role of a managed cell", 1)[1].split("\n## ", 1)[0]
    assert "ledger-pki managed-role" in section
    assert "managed role: statements run: 10, failed: 0" in section
    for secret in ("db.conn", "tokens.json"):
        assert secret not in section


# K-24cb: Azure and Google Cloud.

def test_azure_and_google_cloud_have_a_tie_and_no_other_difference_in_the_limits():
    body = code(SRC)
    assert "pgaadauth_create_principal_with_oid" in body and "'service', false, false" in body
    assert "AzureEntra" in body and "GcpIam" in body
    # A Google Cloud IAM user is made by the Cloud SQL API only, so the step finds it and never makes it.
    gcp = body.split("Tie::GcpIam => (", 1)[1].split("Tie::Lakebase", 1)[0]
    assert "raise exception" in gcp and "create role" not in gcp and "password" not in gcp
    azure = body.split("Tie::AzureEntra => (", 1)[1].split("Tie::GcpIam", 1)[0]
    assert "create role" not in azure and "password" not in azure and "admin" not in azure.replace("false, false", "")


def test_the_two_commands_take_the_clouds_and_what_ties_each_role():
    api = (ROOT / "crates" / "api" / "src" / "main.rs").read_text()
    assert 'Some("azure_entra") => ledger_api::application_role::Tie::AzureEntra' in api
    assert 'Some("gcp_iam") => ledger_api::application_role::Tie::GcpIam' in api
    assert "LEDGER_APPLICATION_OBJECT_ID" in api
    assert '"--object-id"' in MAIN and "--cloud aws|azure|gcp" in MAIN


def test_the_doc_says_what_each_cloud_ties_the_role_to_and_what_is_still_by_hand():
    section = DOC.split("### 7. The application role of a managed cell", 1)[1].split("\n## ", 1)[0]
    for word in ("`--cloud aws`, `azure` or `gcp`", "`--object-id`", "`--role`", "short-lived access token", "ten on AWS, eight on Azure and Google Cloud"):
        assert word in section, word
    assert "Lakebase is made by `ledger-api managed-role`" in section
