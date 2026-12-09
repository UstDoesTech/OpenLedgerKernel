"""K-24ba: a managed AWS cell lets the API machine's own role sign in to its database as one
database role on one cluster, and no other identity. A self-hosted cell is unchanged."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MODULES = ROOT / "infra" / "modules"
API_AWS = MODULES / "api" / "aws"
MANAGED = MODULES / "postgres" / "aws-managed"
API_LAYER = ROOT / "infra" / "envs" / "uk" / "api"
CELLS_LAYER = ROOT / "infra" / "envs" / "uk" / "cells"


def code(path: Path) -> str:
    return "\n".join(l for l in path.read_text().splitlines() if not l.lstrip().startswith("#"))


def test_the_cluster_turns_on_iam_database_authentication():
    assert "iam_database_authentication_enabled = true" in code(MANAGED / "main.tf")


def test_the_machine_may_connect_as_one_role_on_one_cluster_and_nothing_wider():
    text = code(API_AWS / "main.tf")
    doc = re.search(r'data "aws_iam_policy_document" "database" \{(.*?)\n\}\n', text, re.S).group(1)
    assert doc.count("statement {") == 1
    assert 'actions   = ["rds-db:connect"]' in doc
    # The resource names the region, the account, the cluster and the role, with no wildcard.
    assert "dbuser:${var.database_resource_id}/${var.database_role}" in doc
    assert "*" not in doc
    # The grant goes to the machine's own role as an inline policy, and no other principal gets one.
    assert re.search(r'resource "aws_iam_role_policy" "database" \{[^}]*role\s+= aws_iam_role\.api\.id', text, re.S)
    assert "rds-db:" not in text.replace(doc, "")


def test_the_grant_is_made_only_when_the_cell_is_managed():
    text = code(API_AWS / "main.tf")
    for kind, name in (("data", "aws_caller_identity"), ("data", "aws_iam_policy_document"), ("resource", "aws_iam_role_policy")):
        label = "this" if name == "aws_caller_identity" else "database"
        block = re.search(rf'{kind} "{name}" "{label}" \{{\s*count = (.*?)\n', text)
        assert block and block.group(1) == "var.database_resource_id == null ? 0 : 1", (name, label)
    variables = code(API_AWS / "variables.tf")
    assert re.search(r'variable "database_resource_id" \{.*?default\s+= null', variables, re.S)


def test_the_database_role_has_a_default_and_is_never_the_administrator():
    variables = code(API_AWS / "variables.tf")
    assert re.search(r'variable "database_role" \{.*?default\s+= "ledger_app"', variables, re.S)
    assert "ledger_admin" not in code(API_AWS / "main.tf")


def test_the_cluster_id_is_an_identifier_and_reaches_the_api_layer_through_the_cells_outputs():
    assert "aws_rds_cluster.this.cluster_resource_id" in code(MANAGED / "outputs.tf")
    assert "one(concat(module.aws_managed[*].resource_id, module.azure_managed[*].server_id, module.gcp_managed[*].instance_name))" in code(MODULES / "postgres" / "outputs.tf")
    cells_out = code(CELLS_LAYER / "outputs.tf")
    assert "database_resource_id = one(module.cell_aws[*].database_resource_id)" in cells_out
    assert "database_resource_id = local.cell.aws.database_resource_id" in cells_out
    layer = code(API_LAYER / "main.tf")
    assert 'key    = "${local.geo}/cells"' in layer
    aws = re.search(r'module "api_aws" \{(.*?)\n\}', layer, re.S).group(1)
    assert 'local.cells["aws"].kind == "managed"' in aws
    # Azure's and Google Cloud's are tested below (K-24bb, K-24bc).
    assert 'local.cells["azure"].kind == "managed"' in re.search(r'module "api_azure" \{(.*?)\n\}', layer, re.S).group(1)


def test_no_secret_is_a_value_or_an_output_of_the_new_parts():
    for path in (API_AWS / "outputs.tf", MANAGED / "outputs.tf", CELLS_LAYER / "outputs.tf"):
        assert "password" not in code(path).lower().replace("administrator's credential", "")
    assert "database_resource_id" not in code(API_AWS / "outputs.tf")


@pytest.mark.skipif(shutil.which("tofu") is None, reason="tofu is not installed")
def test_the_api_aws_module_validates(tmp_path):
    work = tmp_path / "m"
    shutil.copytree(API_AWS, work, ignore=shutil.ignore_patterns(".terraform*"))
    # The boot module is a sibling in the repository, so keep its relative path working.
    (tmp_path / "api-boot").symlink_to(MODULES / "api-boot")
    src = (work / "main.tf").read_text().replace('"../../api-boot"', '"../api-boot"')
    (work / "main.tf").write_text(src)
    subprocess.run(["tofu", "init", "-backend=false", "-input=false"], cwd=work, check=True, capture_output=True)
    subprocess.run(["tofu", "validate"], cwd=work, check=True, capture_output=True)


# ---- K-24bd: a Lakebase cell's API signs in as a service principal ---------------------------------------

BOOT = MODULES / "api-boot" / "main.tf"
ENVS = ROOT / "infra" / "envs" / "uk"


def test_the_boot_module_reads_a_second_secret_into_db_oauth_json_only_for_a_lakebase_cell():
    text = code(BOOT)
    optional = re.search(r"optional_secret_files = \[(.*?)\]", text, re.S).group(1)
    required = re.search(r"secret_files = \[(.*?)\]", text, re.S).group(1)
    assert "db-oauth" not in optional + required, "the file is not an entry of the API secret, whose read would remove it"
    assert 'var.databricks_secret == "" ? ""' in text, "no second secret means no second fetch and no change to a unit"
    assert "fetch-secrets.sh ${var.databricks_secret} db-oauth.json" in text
    env = re.search(r"  environment = \{(.*?)\n  \}", text, re.S).group(1)
    assert 'LEDGER_DB_OAUTH_FILE      = "${local.secrets_dir}/db-oauth.json"' in env
    migrate = re.search(r"migrate_environment = \{(.*?)\n  \}", text, re.S).group(1)
    assert "LEDGER_DB_OAUTH_FILE   = local.environment.LEDGER_DB_OAUTH_FILE" in migrate
    files = BOOT.parent / "files"
    assert "${databricks_pre}" in (files / "ledger-api.service.tpl").read_text()
    assert "${databricks_pre}" in (files / "ledger-api-migrate.service.tpl").read_text()
    assert "${databricks_refresh}" in (files / "ledger-api-refresh.service.tpl").read_text()


def test_the_boot_module_holds_no_client_secret_only_a_reference_to_where_it_is_kept():
    text = code(BOOT)
    assert "client_secret" not in text and "databricks_service_principal" not in text
    variable = code(BOOT.parent / "variables.tf")
    block_ = variable[variable.index('variable "databricks_secret"') :].split("\n}\n")[0]
    assert 'default     = ""' in block_ and "reference" in block_


@pytest.mark.parametrize("cloud", ["aws", "azure"])
def test_a_lakebase_cell_reads_the_secret_the_access_layer_makes_under_the_name_the_api_module_decides(cloud):
    api = code(API_AWS.parent / cloud / "main.tf")
    assert "databricks_secret = var.lakebase" in api and f'databricks_secret_name = ' in api
    outputs = code(API_AWS.parent / cloud / "outputs.tf")
    assert "databricks_secret_name" in outputs and "value       = local.databricks_secret_name" in outputs
    assert f"module.api_{cloud}.databricks_secret_name" in code(API_LAYER / "outputs.tf")
    layer = code(ENVS / f"lakebase-access-{cloud}" / "main.tf")
    assert "local.machine.databricks_secret_name" in layer
    assert f'local.cells["{cloud}"].kind == "lakebase"' in code(API_LAYER / "main.tf")


@pytest.mark.parametrize("cloud", ["aws", "azure"])
def test_the_secret_holds_the_one_entry_the_machine_writes_as_the_sign_in_file(cloud):
    module = code(MODULES / "databricks-principals" / cloud / "main.tf")
    for field in ("workspace", "client_id", "client_secret", "endpoint"):
        assert re.search(rf"{field}\s+= ", module), field
    assert '"db-oauth.json" = jsonencode(' in module
    assert "startswith(var.workspace_url" in module, "no sign-in file without a workspace address and an endpoint"
    layer = code(ENVS / f"lakebase-access-{cloud}" / "main.tf")
    assert "/branches/production/endpoints/primary" in layer and "local.workspace.workspace_url" in layer


@pytest.mark.parametrize("cloud", ["aws", "azure"])
def test_the_principal_and_its_permission_are_made_only_when_the_cell_is_lakebase(cloud):
    layer = code(ENVS / f"lakebase-access-{cloud}" / "main.tf")
    assert f'enabled = module.kinds.lakebase["{cloud}"]' in layer
    assert len(re.findall(r"enabled\s+= local\.enabled", layer)) == 2, "both the principal and the permission"


@pytest.mark.parametrize("cloud", ["aws", "azure"])
def test_the_machine_gets_no_client_secret_when_federation_is_allowed_and_the_value_is_never_an_output(cloud):
    module = code(MODULES / "databricks-principals" / cloud / "main.tf")
    assert re.search(r"secret\s*=\s*var\.enabled && !var\.federation_allowed", module), "a client secret is made only without federation"
    outputs = code(MODULES / "databricks-principals" / cloud / "outputs.tf")
    assert "databricks_service_principal_secret" not in outputs and ".secret" not in outputs
    layer_outputs = code(ENVS / f"lakebase-access-{cloud}" / "outputs.tf")
    assert "client_secret" not in layer_outputs and "secret_string" not in layer_outputs


# ---- K-24bj: a Lakebase cell's application role ----------------------------------------------------------

API_SRC = ROOT / "crates" / "api" / "src"


def rust(path: Path) -> str:
    return "\n".join(l for l in path.read_text().splitlines() if not l.lstrip().startswith("//"))


def test_the_lakebase_role_is_made_by_the_databricks_function_and_never_given_superuser_or_its_group():
    role = rust(API_SRC / "application_role.rs").split("#[cfg(test)]")[0]
    assert "perform databricks_create_role('{r}', 'SERVICE_PRINCIPAL')" in role
    assert "revoke databricks_superuser from" in role
    assert "grant databricks_superuser" not in role.lower() and "with admin option" not in role
    # Superuser appears only as a power that is taken away ("nosuperuser", "rolsuper") or as the group being revoked.
    for line in role.splitlines():
        if "superuser" in line.lower():
            assert "nosuperuser" in line or "revoke databricks_superuser" in line or "databricks_superuser'" in line or "keeping the role out of" in line, line


def test_the_step_signs_in_as_the_administrator_with_a_token_held_in_memory_and_writes_nothing():
    for path in ("application_role.rs", "main.rs"):
        text = rust(API_SRC / path)
        body = text[text.index("async fn managed_role_command") :] if path == "main.rs" else text
        for writer in ("fs::write", "File::create", "OpenOptions", "fs::copy", "set_var(", "create_dir"):
            assert writer not in body, (path, writer)
    main = rust(API_SRC / "main.rs")
    admin = main[main.index("fn lakebase_administrator") : main.index("async fn managed_role_command")]
    assert "LEDGER_ADMIN_OAUTH_FILE" in admin and "SignIn::LakebaseOauth" in admin
    assert "must not be the API's own LEDGER_DB_OAUTH_FILE" in admin, "the administrator's file is never the API's"
    assert "println" not in admin and "eprintln" not in admin and "format!" not in admin.replace("must not be", "")


def test_a_lakebase_step_names_no_host_user_or_token_when_it_fails():
    main = rust(API_SRC / "main.rs")
    command = main[main.index("async fn managed_role_command") : main.index("#[tokio::main]")]
    assert "the administrator could not sign in to the database: {why}" in command
    # `why` comes from the connection code, whose phrases are fixed and name no host, user or token.
    conn = rust(API_SRC / "dbconn.rs")
    assert "cannot get a token to sign in to the cell's database: {}" in conn and "e.text()" in conn


def test_the_real_database_tests_for_the_lakebase_role_run_in_the_integration_job_without_a_workflow_change():
    tests = (ROOT / "crates" / "api" / "tests" / "application_role_lakebase.rs").read_text()
    assert "port 5431" in tests and tests.count("#[ignore") == tests.count("#[tokio::test]")
    for name in ("running_it_again_changes_nothing", "it_takes_back_the_databricks_superuser_group", "the_role_can_use_the_ledger_schema_and_nothing_else"):
        assert name in tests, name
    workflow = (ROOT / ".github" / "workflows" / "rust.yml").read_text()
    assert "cargo test -p api -- --ignored --test-threads=1" in workflow, "every ignored test of the api crate runs there"


def test_a_lakebase_file_with_no_client_secret_signs_in_by_federation_and_logs_nothing():
    src = rust(API_SRC / "dbauth.rs")
    block = src[src.index("impl TokenSource for LakebaseOauth") : src.index("pub struct Target")]
    assert "urn:ietf:params:oauth:grant-type:token-exchange" in block
    assert "urn:ietf:params:oauth:token-type:jwt" in block
    assert 'text_of(&v, "audience")' in block, "the audience comes from the file, never a default"
    assert "client_credentials" in block, "a file with a client secret works as before"
    for noisy in ("println", "eprintln", "tracing::", "info!", "debug!", "warn!", "error!", "dbg!"):
        assert noisy not in block, noisy
    # Only the regional token service, never the global one, and no secret key is put in the query.
    assert "https://sts.{region}.amazonaws.com" in src
    assert "secret_access_key" in src[src.index("fn sts_identity_query") :]
    assert "X-Amz-Signature" in src[src.index("fn sts_identity_query") :]


def test_the_federation_tests_use_a_simulated_token_endpoint_only():
    tests = (ROOT / "crates" / "api" / "tests" / "token_sources.rs").read_text()
    for name in (
        "on_azure_the_machines_identity_is_traded_and_no_secret_is_sent",
        "on_aws_the_roles_identity_token_is_asked_of_the_regional_service_and_traded",
        "a_file_with_a_client_secret_never_asks_the_cloud_for_an_identity",
        "federation_failures_are_named_and_quote_nothing",
    ):
        assert name in tests, name


def test_connection_recovery_is_proved_on_the_three_node_harness_and_the_identity_keeps_no_token():
    tests = (ROOT / "crates" / "api" / "tests" / "connection_recovery.rs").read_text()
    assert "const PORTS: [u16; 3] = [5431, 5432, 5433]" in tests
    assert tests.count("#[ignore") == 2, "the real-node tests run in the integration job"
    for name in (
        "on_each_node_a_lost_connection_is_made_again_with_a_fresh_token_each_time",
        "a_request_on_a_lost_connection_fails_and_is_not_repeated_unless_the_caller_repeats_it_by_its_key",
        "the_identity_keeps_no_token_so_none_can_outlive_its_expiry",
    ):
        assert name in tests, name
    # The identity holds the source, never a token, so nothing can be kept past its expiry.
    conn = rust(API_SRC / "dbconn.rs")
    identity = conn[conn.index("pub struct Identity") : conn.index("impl Identity")]
    assert "Token" not in identity.replace("TokenSource", "")
    # The connection code only opens connections: it runs no request, so it cannot replay one.
    assert ".execute(" not in conn and ".query(" not in conn.split("#[cfg(test)]")[0]
    workflow = (ROOT / ".github" / "workflows" / "rust.yml").read_text()
    assert "cargo test -p api -- --ignored --test-threads=1" in workflow


API_GCP = MODULES / "api" / "gcp"
GCP_MANAGED = MODULES / "postgres" / "gcp-managed"


def test_the_google_cloud_machine_is_an_iam_database_user_of_one_instance_only_when_the_cell_is_managed():
    text = code(API_GCP / "main.tf")
    user = re.search(r'resource "google_sql_user" "database" \{(.*?)\n\}', text, re.S).group(1)
    assert "count = var.database_resource_id == null ? 0 : 1" in user
    assert 'type     = "CLOUD_IAM_SERVICE_ACCOUNT"' in user
    assert "instance = var.database_resource_id" in user
    assert 'trimsuffix(google_service_account.api.email, ".gserviceaccount.com")' in user
    # One user, for the machine's own service account, and no password anywhere.
    assert text.count('resource "google_sql_user"') == 1 and "password" not in text.lower()
    assert 'default     = null' in code(API_GCP / "variables.tf").split('variable "database_resource_id"')[1]


def test_the_sign_in_role_is_limited_to_the_one_instance_and_the_one_service_account():
    text = code(API_GCP / "main.tf")
    grant = re.search(r'resource "google_project_iam_member" "database" \{(.*?)\n\}', text, re.S).group(1)
    assert "count = var.database_resource_id == null ? 0 : 1" in grant
    assert 'role    = "roles/cloudsql.instanceUser"' in grant
    assert 'member  = "serviceAccount:${google_service_account.api.email}"' in grant
    assert "resource.name ==" in grant and "var.database_resource_id" in grant and "sqladmin.googleapis.com/Instance" in grant
    # No wider Cloud SQL role is given by this module.
    assert "cloudsql.admin" not in text and "cloudsql.editor" not in text and "roles/owner" not in text


def test_the_instance_name_reaches_the_api_layer_for_a_managed_google_cloud_cell_only():
    assert "google_sql_database_instance.this.name" in code(GCP_MANAGED / "outputs.tf")
    assert "module.gcp_managed[*].instance_name" in code(MODULES / "postgres" / "outputs.tf")
    cells_out = code(CELLS_LAYER / "outputs.tf")
    assert "database_resource_id = one(module.cell_gcp[*].database_resource_id)" in cells_out
    assert "database_resource_id = local.cell.gcp.database_resource_id" in cells_out
    layer = code(API_LAYER / "main.tf")
    gcp = re.search(r'module "api_gcp" \{(.*?)\n\}', layer, re.S).group(1)
    assert 'local.cells["gcp"].kind == "managed"' in gcp
    assert "database_user" in code(API_GCP / "outputs.tf") and "password" not in code(API_GCP / "outputs.tf").lower()


API_AZURE = MODULES / "api" / "azure"
AZURE_MANAGED = MODULES / "postgres" / "azure-managed"


def test_a_managed_azure_server_has_an_entra_administrator_and_no_password_sign_in():
    text = code(AZURE_MANAGED / "main.tf")
    assert "active_directory_auth_enabled = true" in text and "password_auth_enabled         = false" in text
    assert text.count('resource "azurerm_postgresql_flexible_server_active_directory_administrator"') == 1
    assert "administrator_login_password" not in text.lower()


def test_the_azure_machine_is_named_as_the_one_database_principal_only_when_the_cell_is_managed():
    out = code(API_AZURE / "outputs.tf")
    block = re.search(r'output "database_principal" \{(.*?)\n\}', out, re.S).group(1)
    assert "var.database_resource_id == null ? null" in block
    assert "azurerm_linux_virtual_machine.api.identity[0].principal_id" in block
    assert "role      = var.database_role" in block
    assert 'default     = null' in code(API_AZURE / "variables.tf").split('variable "database_resource_id"')[1]
    # The module gives the identity no database right of its own: the right to sign in is a database
    # principal, which K-24cb makes for this object id only. The one exception is the one-off role step
    # (K-24cda), where the machine is an administrator of the server for one apply, and only then.
    text = code(API_AZURE / "main.tf")
    # Two for the machine itself (its secret and the registry), and one that gives a self-hosted
    # cell's database machines the right to write the API secret (K-19dc), made for none of them here.
    assert text.count("azurerm_role_assignment") == text.count('resource "azurerm_role_assignment"') == 4
    # The fourth is the Lakebase administrator's secret (K-24bo), made only while the one-off role step is on.
    assert re.search(r'resource "azurerm_role_assignment" "administrator_secret" \{\s*count\s+= local\.lakebase_administrator \? 1 : 0', text)
    assert text.count('resource "azurerm_role_assignment" "database_node_secret"') == 1
    assert text.count("azurerm_postgresql") == text.count('resource "azurerm_postgresql_flexible_server_active_directory_administrator" "machine"') == 1
    admin = re.search(r'resource "azurerm_postgresql_flexible_server_active_directory_administrator" "machine" \{(.*?)\n\}', text, re.S).group(1)
    assert "count = var.create_database_role && !var.lakebase ? 1 : 0" in admin  # a Lakebase cell has no server (K-24bo)
    assert text.count("DBforPostgreSQL") == 1  # only the pattern that names the server
    assert "password" not in text.lower().replace("disable_password_authentication", "")


def test_the_server_id_reaches_the_api_layer_for_a_managed_azure_cell_only():
    assert "azurerm_postgresql_flexible_server.this.id" in code(AZURE_MANAGED / "outputs.tf")
    cells_out = code(CELLS_LAYER / "outputs.tf")
    assert "database_resource_id = one(module.cell_azure[*].database_resource_id)" in cells_out
    assert "database_resource_id = local.cell.azure.database_resource_id" in cells_out


# ---- K-24br: the sign-in token calls have a longer limit, a retry and a fixed total time -------------------------

DBAUTH = (ROOT / "crates" / "api" / "src" / "dbauth.rs").read_text()


def test_each_identity_call_has_a_limit_a_five_second_lookup_does_not_exceed_and_a_fixed_number_of_tries():
    assert "attempt_limit: Duration::from_secs(15)" in DBAUTH and "attempts: 3," in DBAUTH
    assert "pause: Duration::from_millis(500)" in DBAUTH
    assert "Duration::from_secs(5), work" not in DBAUTH
    assert "tokio::time::timeout(limit, work)" in DBAUTH
    # Every call, for every cloud, goes through the one function that has the limit and the retry.
    assert DBAUTH.count("call_once(") == 2  # its definition and the one place it is used
    assert "call_with(CALL_POLICY, method, url, headers, body).await" in DBAUTH


def test_only_an_unavailable_answer_is_tried_again_and_a_refused_or_malformed_one_never_is():
    body = DBAUTH.split("async fn call_with(", 1)[1].split("async fn call_once(", 1)[0]
    assert "Err(TokenError::Unavailable) if tries < policy.attempts" in body
    assert "reply.status >= 500 && tries < policy.attempts" in body
    assert "Refused" not in body and "Malformed" not in body
    assert "other => return other" in body


def test_every_sign_in_source_is_wrapped_in_the_fixed_total_time_and_the_error_text_is_unchanged():
    wrapper = DBAUTH.split("pub fn source_for(", 1)[1].split("fn unbounded_source_for(", 1)[0]
    assert "Arc::new(Bounded {" in wrapper and "limit: SIGN_IN_LIMIT" in wrapper
    assert "pub const SIGN_IN_LIMIT: Duration = Duration::from_secs(60);" in DBAUTH
    for text in ("the identity service did not answer", "the identity service refused this machine's identity",
                 "the identity service gave an answer that is not a token"):
        assert f'"{text}"' in DBAUTH
    # The refusal text names no host, user or token.
    assert not re.search(r'TokenError::\w+ => "[^"]*(\{|host|user|token:)', DBAUTH.split("pub fn text(", 1)[1].split("}", 2)[0])


# ---- K-24bq: the Lakebase sign-in file may name the scope it asks for ---------------------------------------------

def test_the_lakebase_sign_in_takes_its_scope_from_the_file_and_defaults_to_all_apis():
    assert 'const DEFAULT_SCOPE: &str = "all-apis";' in DBAUTH
    body = DBAUTH.split("impl TokenSource for LakebaseOauth {", 1)[1].split("\n// ----", 1)[0]
    assert "let scope = scope_of(&v)?;" in body
    # Both ways of asking (secret and federation) send the file's scope, and neither has it written in.
    assert "scope=all-apis" not in body
    assert body.count("encode(&scope)") == 2
    # A value that is not plain text is a malformed file.
    fn = DBAUTH.split("fn scope_of(", 1)[1].split("const DEFAULT_SCOPE", 1)[0]
    assert "TokenError::Malformed" in fn and "len() <= 200" in fn


def test_the_scope_is_documented_with_the_narrowest_scope_and_the_by_hand_check():
    text = (ROOT / "docs" / "lakebase-fit.md").read_text()
    section = text.split("## The scope of the sign-in", 1)[1].split("\n## ", 1)[0]
    assert "`scope`" in section and "all-apis" in section
    assert "Checked on 2026-12-08 by a person on a throwaway project" in section
    # The narrowest scope is named, with the call it covers.
    assert "The narrowest scope is `postgres`" in section and "/api/2.0/postgres/credentials" in section


# ---- K-24bp: a role that already exists and the administrator may not alter -----------------------------------

ROLE = (ROOT / "crates" / "api" / "src" / "application_role.rs").read_text()


def test_a_lakebase_run_checks_the_right_to_alter_the_role_before_it_changes_it_and_stops_with_fixed_text():
    run = ROLE.split("pub async fn apply_with", 1)[1].split("#[cfg(test)]", 1)[0]
    assert 'if *doing == MAKING' in run and "plan.alter_check()" in run
    assert "RoleError::NotAlterable" in run
    # The check is for Lakebase only and rests on the ADMIN option, which only a role's maker gets.
    check = ROLE.split("pub fn alter_check(", 1)[1].split("pub fn statements(", 1)[0]
    assert "self.tie != Tie::Lakebase" in check and "admin_option" in check and "rolsuper" in check
    text = ROLE.split("const NOT_ALTERABLE: &str =", 1)[1].split("\";\n", 1)[0]
    text = re.sub(r"\\\n\s*", "", text)  # the string is written over several lines with a continuation
    assert "checking the administrator may alter the role" in text
    assert "A person deletes the role in the project's Roles page and runs the step again" in text
    assert "{" not in text  # a fixed text: nothing is put into it


def test_the_role_that_already_exists_is_documented_with_what_the_by_hand_check_found():
    section = (ROOT / "docs" / "lakebase-fit.md").read_text().split("## A role that already exists", 1)[1].split("\n## ", 1)[0]
    assert "ADMIN option" in section and "Roles page" in section
    assert "Found by a person on a throwaway project on 2026-12-08" in section
    assert "ADMIN option on it" in section and "Neither giving the principal its workspace access" in section
    # The order a first apply runs in: the access layer first, then the machine and its one-off unit.
    order = (ROOT / "docs" / "infrastructure.md").read_text().split("Order: apply", 1)[1].split("\n", 1)[0]
    assert order.index("lakebase-access") < order.index("replace the machine")
