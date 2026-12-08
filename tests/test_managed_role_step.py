"""K-24cc: an API machine makes its managed cell's application role, once. A managed database has a
private address only, so a hosted runner cannot do it. These hold the boot module, the AWS grant and
the layer; the command itself is proven in crates/api/tests/binary.rs and crates/pki/tests/application_role.rs."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOT = ROOT / "infra" / "modules" / "api-boot"
API_AWS = ROOT / "infra" / "modules" / "api" / "aws"
API_GCP = ROOT / "infra" / "modules" / "api" / "gcp"
API_AZURE = ROOT / "infra" / "modules" / "api" / "azure"
LAYER = ROOT / "infra" / "envs" / "uk" / "api"


def tf(path):
    return "\n".join(l for l in path.read_text().splitlines() if not l.lstrip().startswith("#"))


def test_the_step_is_off_by_default_at_every_level():
    for path, name in ((BOOT, "create_database_role"), (API_AWS, "create_database_role"), (API_GCP, "create_database_role"), (API_AZURE, "create_database_role"), (LAYER, "create_database_role")):
        text = tf(path / "variables.tf")
        block = re.search(rf'variable "{name}" \{{(.*?)\n\}}', text, re.S).group(1)
        assert re.search(r"default\s+= false", block), path


def test_the_unit_and_the_fetch_script_exist_only_when_the_step_is_on():
    main = tf(BOOT / "main.tf")
    assert re.search(r"units = concat\(var\.create_database_role \? \[\s*\{\s*name\s+= \"ledger-api-managed-role\.service\"", main)
    assert 'var.create_database_role ? [\n        { path = "/opt/ledger-api/fetch-administrator.sh"' in main.replace("\r", "") or \
        re.search(r'var\.create_database_role \? \[\s*\{ path = "/opt/ledger-api/fetch-administrator\.sh"', main)
    assert re.search(r'fetch_administrator = var\.create_database_role \? file\(', main)
    assert 'role_lines = var.create_database_role ? "Requires=ledger-api-managed-role.service' in main


def test_only_aws_google_cloud_and_azure_can_have_it_and_it_needs_the_secret_reference():
    v = tf(BOOT / "variables.tf")
    assert 'condition     = !var.create_database_role || contains(["aws", "gcp", "azure"], var.cloud)' in v
    assert 'condition     = !var.create_database_role || var.administrator_secret != ""' in v
    a = tf(API_AWS / "variables.tf")
    assert "!var.create_database_role || (var.administrator_secret_arn != null && var.database_resource_id != null)" in a
    g = tf(API_GCP / "variables.tf")
    assert "!var.create_database_role || (var.administrator_email != null && var.database_resource_id != null)" in g
    assert "!var.create_database_role || var.database_resource_id != null" in tf(API_AZURE / "variables.tf")


def test_the_machines_role_may_read_the_administrators_secret_only_while_the_step_is_on_and_only_that_secret():
    text = tf(API_AWS / "main.tf")
    doc = re.search(r'data "aws_iam_policy_document" "administrator" \{(.*?)\n\}', text, re.S).group(1)
    assert "count = var.create_database_role ? 1 : 0" in doc
    assert doc.count("statement {") == 1
    assert re.search(r'actions\s+= \["secretsmanager:GetSecretValue"\]', doc)
    assert re.search(r"resources\s+= \[var\.administrator_secret_arn\]", doc) and "*" not in doc
    res = re.search(r'resource "aws_iam_role_policy" "administrator" \{(.*?)\n\}', text, re.S).group(1)
    assert "count = var.create_database_role ? 1 : 0" in res and "aws_iam_role.api.id" in res
    # No other policy of the machine names the administrator's secret.
    others = text.replace(doc, "").replace(res, "")
    assert "administrator_secret_arn" not in others.replace("var.administrator_secret_arn == null ? \"\" : var.administrator_secret_arn", "")


def test_the_secret_reference_is_never_an_output_and_the_credential_never_a_value():
    assert "administrator" not in tf(API_AWS / "outputs.tf") and "administrator" not in tf(BOOT / "outputs.tf")
    for path in list(BOOT.rglob("*.tf")) + list(API_AWS.glob("*.tf")) + list(LAYER.glob("*.tf")):
        assert not re.search(r"password\s*=", tf(path)), path


def test_the_unit_gives_the_administrators_file_to_its_own_container_only_and_removes_it_on_success_and_failure():
    unit = (BOOT / "files" / "ledger-api-managed-role.service.tpl").read_text()
    assert "--volume /run/ledger-administrator:/run/administrator:ro" in unit
    assert unit.rstrip().count("ExecStartPost=/usr/bin/rm -rf /run/ledger-administrator") == 1
    # Once it has worked it is skipped, so a reboot after the grant is gone cannot stop the API.
    assert "ConditionPathExists=!/etc/ledger-api/application-role-made" in unit
    assert unit.index("rm -rf /run/ledger-administrator") < unit.index("touch /etc/ledger-api/application-role-made")
    assert "ExecStopPost=/usr/bin/rm -rf /run/ledger-administrator" in unit
    assert unit.index("fetch-administrator.sh") < unit.index("ExecStart=/opt/ledger-api/report.sh role /usr/bin/docker run")
    assert re.search(r"docker run .* \$\{image\} managed-role\n", unit)
    for other in ("ledger-api.service.tpl", "ledger-api-migrate.service.tpl", "ledger-api-refresh.service.tpl"):
        text = (BOOT / "files" / other).read_text()
        assert "ledger-administrator" not in text and "administrator" not in text.lower().replace("administrator's", ""), other


def test_the_fetch_script_writes_to_memory_only_keeps_it_private_and_prints_nothing_secret():
    script = (BOOT / "files" / "fetch-administrator-aws.sh").read_text()
    assert "dir=/run/ledger-administrator" in script and "umask 077" in script
    assert "/etc/ledger-api/secrets" in script and 'secrets/db.conn' in script  # reads host and port only
    assert "> /etc/ledger-api" not in script and "write-secrets.sh" not in script
    # The only things it prints are fixed phrases, to the error stream: no echo quotes a variable.
    for line in script.splitlines():
        if re.match(r"\s*(echo|printf)\b", line) or "|| { echo" in line or "&& { echo" in line:
            assert ">&2" in line, line
            for quoted in re.findall(r'echo "([^"]*)"', line):
                assert "$" not in quoted.replace("$attempt", ""), line  # the attempt number is a count
    assert "here-document" in script and "<<CONNECTION" in script
    assert "set -x" not in script and "xtrace" not in script


def test_the_schema_step_and_the_api_wait_for_the_role_step_when_it_is_on():
    main = tf(BOOT / "main.tf")
    assert "role_lines            = local.role_lines" in main
    assert "${role_lines}" in (BOOT / "files" / "ledger-api-migrate.service.tpl").read_text()
    assert 'migration_lines       = "${local.migration_lines}${local.role_lines}"' in main  # the API unit's own lines
    unit = (BOOT / "files" / "ledger-api-managed-role.service.tpl").read_text()
    assert "Before=ledger-api-migrate.service ledger-api.service" in unit


def test_the_layer_names_the_cells_secret_only_for_a_managed_aws_cell_and_the_administrator_only_for_a_managed_google_cloud_one():
    layer = tf(LAYER / "main.tf")
    aws = re.search(r'module "api_aws" \{(.*?)\n\}', layer, re.S).group(1)
    assert "create_database_role      = var.create_database_role" in aws
    assert 'local.cells["aws"].kind == "managed" ? local.cells["aws"].secret_ref : null' in aws
    azure = re.search(r'module "api_azure" \{(.*?)\n\}', layer, re.S).group(1)
    assert "create_database_role         = var.create_database_role" in azure
    assert "administrator" not in azure.replace("administrator_ssh_public_key", "")  # nothing names an administrator
    gcp = re.search(r'module "api_gcp" \{(.*?)\n\}', layer, re.S).group(1)
    assert "create_database_role    = var.create_database_role" in gcp
    assert 'local.cells["gcp"].kind == "managed" ? trimprefix(local.cells["gcp"].secret_ref, "gcp-iam:") : null' in gcp


def test_the_runbook_says_when_to_turn_it_on_and_off_and_what_it_costs():
    doc = (ROOT / "docs" / "runbooks" / "applying-the-ledger-schema.md").read_text()
    section = doc.split("## Making a managed cell's application role", 1)[1].split("\n## ", 1)[0]
    for word in ("TF_VAR_create_database_role", "administrator", "off again", "replace"):
        assert word in section, word


def test_the_administrators_file_belongs_to_the_images_user_so_its_container_can_read_it():
    # The first run on a real machine failed with "cannot read /run/administrator/admin.conn: Permission
    # denied": the file was root's, and the image runs as uid 10001 with every capability dropped.
    script = (BOOT / "files" / "fetch-administrator-aws.sh").read_text()
    assert 'owner="${LEDGER_API_SECRETS_OWNER:-10001:10001}"' in script
    assert 'chown "$owner" "$dir"' in script
    assert script.index('chmod 0400 "$dir/admin.conn.new"') < script.index('mv "$dir/admin.conn.new"')
    assert script.index('chown "$owner" "$dir/admin.conn.new"') < script.index('mv "$dir/admin.conn.new"')
    dockerfile = (ROOT / "images" / "api" / "Dockerfile").read_text()
    assert "--uid 10001" in dockerfile and "USER 10001" in dockerfile
    write = (BOOT / "files" / "write-secrets.sh").read_text()
    assert 'owner="${LEDGER_API_SECRETS_OWNER:-10001:10001}"' in write  # the same owner as the API's own secrets


# K-24cd: Google Cloud.

def test_the_machines_service_account_may_make_a_token_for_the_administrator_only_while_the_step_is_on_and_only_for_that_account():
    text = tf(API_GCP / "main.tf")
    res = re.search(r'resource "google_service_account_iam_member" "administrator_token" \{(.*?)\n\}', text, re.S).group(1)
    assert "count = var.create_database_role ? 1 : 0" in res
    assert 'service_account_id = "projects/${data.google_project.this[0].project_id}/serviceAccounts/${var.administrator_email}"' in res
    assert re.search(r'role\s+= "roles/iam\.serviceAccountTokenCreator"', res)
    assert 'member             = "serviceAccount:${google_service_account.api.email}"' in res
    # It is the one grant on any service account, and no project-wide token right is given.
    assert text.count("google_service_account_iam_member") == 1
    assert text.count("roles/iam.serviceAccountTokenCreator") == 1  # and never as a project binding
    for project_binding in re.findall(r'resource "google_project_iam_member" "\w+" \{(.*?)\n\}', text, re.S):
        assert "serviceAccountTokenCreator" not in project_binding


def test_the_google_cloud_fetch_script_makes_the_token_in_memory_and_puts_it_on_no_command_line_and_prints_nothing_secret():
    script = (BOOT / "files" / "fetch-administrator-gcp.sh").read_text()
    assert "dir=/run/ledger-administrator" in script and "umask 077" in script
    assert 'secrets/db.conn' in script and "> /etc/ledger-api" not in script and "write-secrets.sh" not in script
    assert "sqlservice.login" in script and ":generateAccessToken" in script
    assert "-H @<(printf 'Authorization: Bearer %s\\n' \"$mine\")" in script  # the machine's token is in no argument
    assert not re.search(r"-H ['\"]Authorization: Bearer \$", script)
    assert not re.search(r"curl[^\n]*\$password|curl[^\n]*\$mine", script)
    for line in script.splitlines():
        if re.match(r"\s*(echo|printf)\b", line) or "|| { echo" in line or "&& { echo" in line:
            if "Authorization" in line:
                continue
            assert ">&2" in line, line
            for quoted in re.findall(r'echo "([^"]*)"', line):
                assert "$" not in quoted.replace("$attempt", ""), line
    assert "<<CONNECTION" in script and "set -x" not in script and "xtrace" not in script
    assert script.index('chmod 0400 "$dir/admin.conn.new"') < script.index('mv "$dir/admin.conn.new"')
    assert script.index('chown "$owner" "$dir/admin.conn.new"') < script.index('mv "$dir/admin.conn.new"')
    assert 'owner="${LEDGER_API_SECRETS_OWNER:-10001:10001}"' in script
    assert "user=${administrator%.gserviceaccount.com}" in script
    # The administrator is the one name that script is given, and Cloud SQL's user for it drops the suffix.
    managed = (ROOT / "infra" / "modules" / "postgres" / "gcp-managed" / "main.tf").read_text()
    assert re.search(r'trimsuffix\(var\.administrator_email, "\.gserviceaccount\.com"\)', managed)


def test_the_google_cloud_unit_is_the_same_unit_and_names_the_iam_user_to_limit():
    main = tf(BOOT / "main.tf")
    assert 'LEDGER_APPLICATION_ROLE = var.application_role' in main
    assert 'var.application_role == "" ? local.role_environment_base' in main
    gcp = tf(API_GCP / "main.tf")
    boot = re.search(r'module "boot" \{(.*?)\n\}', gcp, re.S).group(1)
    assert "create_database_role = var.create_database_role" in boot
    assert 'administrator_secret = var.administrator_email == null ? "" : var.administrator_email' in boot
    assert 'application_role     = coalesce(one(google_sql_user.database[*].name), "")' in boot
    assert "application_role" in tf(BOOT / "variables.tf")
    # The role it limits is the one the manifest carries, and the command reads it from this setting.
    assert "LEDGER_APPLICATION_ROLE" in (ROOT / "crates" / "api" / "src" / "main.rs").read_text()


def test_no_google_cloud_output_or_value_holds_the_administrators_token():
    for path in list(API_GCP.glob("*.tf")) + list(BOOT.rglob("*.tf")):
        text = tf(path)
        assert not re.search(r"password\s*=", text), path
    assert "administrator" not in tf(API_GCP / "outputs.tf")


# K-24cda: Azure.

def test_the_machine_is_an_administrator_of_the_server_only_while_the_step_is_on_and_only_of_that_server():
    text = tf(API_AZURE / "main.tf")
    res = re.search(r'resource "azurerm_postgresql_flexible_server_active_directory_administrator" "machine" \{(.*?)\n\}', text, re.S).group(1)
    assert "count = var.create_database_role ? 1 : 0" in res
    assert "server_name         = local.server.name" in res and "resource_group_name = local.server.group" in res
    assert "object_id           = azurerm_linux_virtual_machine.api.identity[0].principal_id" in res
    assert 'principal_name      = var.name' in res and 'principal_type      = "ServicePrincipal"' in res
    # The server is the one the cell's resource id names, and nothing else is administered.
    assert 'regex("^/subscriptions/[^/]+/resourceGroups/(?P<group>[^/]+)/providers/Microsoft\\\\.DBforPostgreSQL/flexibleServers/(?P<name>[^/]+)$", var.database_resource_id)' in text
    assert text.count("azurerm_postgresql_flexible_server_active_directory_administrator") == 1
    # It is removed again when the setting is off, because it is a counted resource of this module.
    boot = re.search(r'module "boot" \{(.*?)\n\}', text, re.S).group(1)
    assert "create_database_role = var.create_database_role" in boot
    assert 'administrator_secret = var.create_database_role ? var.name : ""' in boot


def test_the_azure_fetch_script_signs_in_as_the_machine_in_memory_and_prints_nothing_secret():
    script = (BOOT / "files" / "fetch-administrator-azure.sh").read_text()
    assert "dir=/run/ledger-administrator" in script and "umask 077" in script
    assert re.search(r"resource=https%3A%2F%2Fossrdbms-aad\.database\.windows\.net\"", script) and "-H Metadata:true" in script
    assert 'secrets/db.conn' in script and "> /etc/ledger-api" not in script and "write-secrets.sh" not in script
    assert "<<CONNECTION" in script and "set -x" not in script and "xtrace" not in script
    assert not re.search(r"curl[^\n]*\$password", script)
    for line in script.splitlines():
        if re.match(r"\s*(echo|printf)\b", line) or "|| { echo" in line or "&& { echo" in line:
            if line.strip().startswith("printf '%s\\n' \"$object_id\""):
                continue  # writes the object id to its own file, which only the unit's container reads
            assert ">&2" in line, line
            for quoted in re.findall(r'echo "([^"]*)"', line):
                assert "$" not in quoted.replace("$attempt", ""), line
    # The object id is read from the token's own claim and checked, and its file is private and the image user's.
    assert "jq -r .oid" in script and "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}" in script
    assert script.index('chmod 0400 "$dir/object-id"') < script.index('chown "$owner" "$dir/object-id"')
    assert script.index('chmod 0400 "$dir/admin.conn.new"') < script.index('mv "$dir/admin.conn.new"')
    assert 'owner="${LEDGER_API_SECRETS_OWNER:-10001:10001}"' in script
    assert 'user=$user' in script and 'user="$1"' in script


def test_the_azure_unit_reads_the_object_id_from_the_units_own_file_and_the_command_prints_none_of_it():
    main = tf(BOOT / "main.tf")
    assert 'var.cloud == "azure" ? merge(local.role_environment_role' in main
    assert 'LEDGER_APPLICATION_OBJECT_ID_FILE = "/run/administrator/object-id"' in main
    # That directory is the one only the unit's container mounts, and the API's never does.
    unit = (BOOT / "files" / "ledger-api-managed-role.service.tpl").read_text()
    assert "--volume /run/ledger-administrator:/run/administrator:ro" in unit
    for other in ("ledger-api.service.tpl", "ledger-api-migrate.service.tpl", "ledger-api-refresh.service.tpl"):
        assert "OBJECT_ID" not in (BOOT / "files" / other).read_text()
    api = (ROOT / "crates" / "api" / "src" / "main.rs").read_text()
    assert "LEDGER_APPLICATION_OBJECT_ID_FILE" in api


# ---- K-24bo: a Lakebase cell, signed in as the project's administrator service principal (D-29) ----------


def test_a_lakebase_cell_gets_the_lakebase_fetch_script_and_every_other_cell_the_one_it_had():
    main = tf(BOOT / "main.tf")
    assert 'fetch-administrator-${var.databricks_secret == "" ? var.cloud : "lakebase"}.sh' in main
    assert (BOOT / "files" / "fetch-administrator-lakebase.sh").is_file()
    for cloud in ("aws", "azure", "gcp"):
        assert (BOOT / "files" / f"fetch-administrator-{cloud}.sh").is_file()


def test_the_lakebase_fetch_writes_the_two_files_to_memory_only_through_the_writer_and_prints_nothing():
    script = (BOOT / "files" / "fetch-administrator-lakebase.sh").read_text()
    code = "\n".join(l for l in script.splitlines() if not l.lstrip().startswith("#"))
    assert "dir=/run/ledger-administrator" in code and "umask 077" in code
    assert 'LEDGER_API_SECRETS_DIR="$dir"' in code and "/opt/ledger-api/fetch-secrets.sh" in code
    assert "admin-oauth.json admin.conn" in code
    # Never to disk, never to the API's directory, no command line holds a value, nothing is printed.
    assert "/etc/ledger-api/secrets" not in code and "set -x" not in code and "xtrace" not in code
    assert not re.search(r"^\s*(echo|printf|cat)\b", code, re.M)
    assert 'chown "$owner" "$dir"' in code


def test_the_lakebase_role_step_signs_in_as_the_administrator_with_its_own_files_and_never_the_apis():
    main = tf(BOOT / "main.tf")
    block = re.search(r"role_environment_lakebase = \{(.*?)\n  \}", main, re.S).group(1)
    assert 'LEDGER_DB_SIGN_IN       = "lakebase_oauth"' in block
    assert '"/run/administrator/admin.conn"' in block and '"/run/administrator/admin-oauth.json"' in block
    assert "LEDGER_APPLICATION_ROLE = var.application_role" in block
    # The API's own sign-in file is named, so the command can refuse an administrator file that is the same.
    assert "LEDGER_DB_OAUTH_FILE    = local.environment.LEDGER_DB_OAUTH_FILE" in block
    assert "/run/administrator/admin-oauth.json" != "${secrets_dir}/db-oauth.json"
    assert "LEDGER_DB_SIGN_IN_FILE" not in block and "OBJECT_ID" not in block and "PASSWORD" not in block.upper()
    assert "role_environment = local.lakebase ? local.role_environment_lakebase : local.role_environment_cloud" in main


def test_a_lakebase_cell_needs_the_application_id_as_a_lower_case_uuid_and_other_cells_are_untouched():
    text = tf(BOOT / "variables.tf")
    block = re.search(r'variable "application_role" \{(.*?)\n\}', text, re.S).group(1)
    assert 'var.databricks_secret == ""' in block and "[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}" in block
    assert "!var.create_database_role" in block


def test_the_administrators_credentials_are_never_a_value_an_output_or_in_state_on_the_boot_side():
    for name in ("main.tf", "variables.tf", "outputs.tf"):
        text = tf(BOOT / name)
        assert "client_secret" not in text.lower(), name
        assert "admin-oauth.json" not in tf(BOOT / "outputs.tf")
    # The unit reads a reference, as every other cell's step does. The reference is the only thing passed.
    assert "administrator_secret" in (BOOT / "files" / "ledger-api-managed-role.service.tpl").read_text()


def test_the_lakebase_fetch_script_writes_exactly_the_two_files_privately_and_stops_on_a_missing_one(tmp_path):
    import json
    import os
    import subprocess

    memory = tmp_path / "memory"
    stub = tmp_path / "fetch-secrets.sh"
    # A stand-in for the cloud's fetch script: it hands the secret's contents to the real writer.
    stub.write_text('#!/usr/bin/env bash\nshift\ncat "$STUB_SECRET" | "$WRITER" "$@"\n')
    stub.chmod(0o755)
    script = (BOOT / "files" / "fetch-administrator-lakebase.sh").read_text()
    script = script.replace("/run/ledger-administrator", str(memory)).replace("/opt/ledger-api/fetch-secrets.sh", str(stub))
    runner = tmp_path / "fetch-administrator.sh"
    runner.write_text(script)
    runner.chmod(0o755)
    me = f"{os.getuid()}:{os.getgid()}"
    env = {**os.environ, "LEDGER_API_SECRETS_OWNER": me, "WRITER": str(BOOT / "files" / "write-secrets.sh")}

    whole = tmp_path / "whole.json"
    whole.write_text(json.dumps({"admin-oauth.json": '{"workspace": "<w>"}', "admin.conn": "host=<h> user=<u> dbname=<d>", "extra": "x"}))
    done = subprocess.run([str(runner), "ref"], env={**env, "STUB_SECRET": str(whole)}, capture_output=True, text=True)
    assert done.returncode == 0 and done.stdout == "" and done.stderr == ""
    assert sorted(p.name for p in memory.iterdir()) == ["admin-oauth.json", "admin.conn"]
    for name in ("admin-oauth.json", "admin.conn"):
        assert oct((memory / name).stat().st_mode & 0o777) == "0o400"
    assert oct(memory.stat().st_mode & 0o777) == "0o700"

    half = tmp_path / "half.json"
    half.write_text(json.dumps({"admin.conn": "host=<h> user=<u> dbname=<d>"}))
    fresh = tmp_path / "memory2"
    script2 = runner.read_text().replace(str(memory), str(fresh))
    runner.write_text(script2)
    stopped = subprocess.run([str(runner), "ref"], env={**env, "STUB_SECRET": str(half)}, capture_output=True, text=True)
    assert stopped.returncode != 0
    assert not (fresh / "admin-oauth.json").exists() and not (fresh / "admin.conn").exists()
