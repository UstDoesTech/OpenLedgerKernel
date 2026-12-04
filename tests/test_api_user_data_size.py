"""The API machine's boot configuration fits EC2's user data with every step switched on.

EC2 holds 16,384 bytes of user data. With the role step and the schema step both on, the configuration was
19,362 bytes, and `tofu plan` refused it. The scripts are now gzip-compressed (Ignition undoes that when it
writes each file) and the units are written as compressed files without their comment lines (systemd ignores them).

There is no OpenTofu in this test, so it renders the same templates with values as long as the real ones and
does the same two steps. Go's gzip is not Python's, so the limit it holds is well under EC2's, not at it.
"""
import base64
import gzip
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BOOT = ROOT / "infra" / "modules" / "api-boot"
EC2_LIMIT = 16_384
# The values below make the plain configuration about 8% longer than the real one, so the real compact one is
# a little under what this test sees (about 11,800). 14,000 keeps a margin of about 15% under EC2's limit for
# the difference between Go's gzip and Python's, and for longer names.
OUR_LIMIT = 14_000

# As long as the real values, and no real name in them.
ARN = "arn:aws:secretsmanager:eu-west-2:000000000000:secret:" + "a" * 20 + "-api/api-" + "b" * 6
IMAGE = "000000000000.dkr.ecr.eu-west-2.amazonaws.com/ten_example/api@sha256:" + "c" * 64
FILES = "db.conn tokens.json internal-auth.json cells.json server.crt server.key ca.crt etcd-ca.crt etcd-client.crt etcd-client.key optional:db-ca.crt optional:users.json optional:db-sign-in"
ENV = " ".join(f"--env LEDGER_{name}=/run/secrets/api/{name.lower()}.file" for name in [
    "CELLS_FILE", "DB_CA_FILE", "DB_FILE", "DB_OAUTH_FILE", "DB_SIGN_IN_FILE", "ETCD_CA_FILE", "ETCD_CERT_FILE", "ETCD_KEY_FILE",
    "INTERNAL_AUTH_FILE", "TLS_CA_FILE", "TLS_CERT_FILE", "TLS_KEY_FILE", "TOKENS_FILE", "USERS_FILE"]) + \
    " --env LEDGER_ETCD_ENDPOINTS=" + ",".join(f"https://10.{i}.64.10:2379" for i in range(11, 16)) + \
    " --env LEDGER_TRUSTED_PROXIES=10.11.192.0/20,10.11.208.0/20,10.11.224.0/20 --env LEDGER_NODE=example-aws-001"
VALUES = {
    "name": "example-aws-001",
    "image": IMAGE,
    "login_arguments": "eu-west-2 000000000000.dkr.ecr.eu-west-2.amazonaws.com",
    "secret_arguments": f"{ARN} {FILES}",
    "administrator_secret": "arn:aws:secretsmanager:eu-west-2:000000000000:secret:rds!cluster-" + "d" * 36 + "-" + "e" * 6,
    "environment_arguments": ENV,
    "public_port": 8443,
    "internal_port": 8444,
    "every_minutes": 5,
    "migration_lines": "Requires=ledger-api-migrate.service\nAfter=ledger-api-migrate.service\nRequires=ledger-api-managed-role.service\nAfter=ledger-api-managed-role.service\n",
    # A Lakebase cell's second secret, as long as a real reference (a name-only ARN or a vault address).
    "databricks_pre": "ExecStartPre=/opt/ledger-api/report.sh fetch-databricks /opt/ledger-api/fetch-secrets.sh " + ARN.replace("-api/api-", "-api/databricks-client").split("-bbbbbb")[0] + " db-oauth.json\n",
    "databricks_refresh": "\nExecStart=/opt/ledger-api/fetch-secrets.sh " + ARN.replace("-api/api-", "-api/databricks-client").split("-bbbbbb")[0] + " db-oauth.json",
    "role_lines": "Requires=ledger-api-managed-role.service\nAfter=ledger-api-managed-role.service\n",
}
UNITS = ["ledger-api-managed-role.service", "ledger-api-migrate.service", "ledger-api.service", "ledger-api-refresh.service", "ledger-api-refresh.timer"]
SCRIPTS = [
    ROOT / "infra" / "modules" / "node-boot" / "files" / "registry-login-aws.sh",
    BOOT / "files" / "fetch-secrets-aws.sh",
    BOOT / "files" / "write-secrets.sh",
    BOOT / "files" / "report.sh",
    BOOT / "files" / "fetch-administrator-aws.sh",
]


def render(path):
    text = path.read_text()
    assert "%{" not in text, "the test does not read template directives"
    return re.sub(r"\$\{([a-z_]+)\}", lambda m: str(VALUES[m.group(1)]), text)


def strip(text):
    return "\n".join(line for line in text.split("\n") if not line.lstrip().startswith("#"))


def ignition(compact):
    files = []
    for script in SCRIPTS:
        data = script.read_bytes()
        if compact:
            source, extra = base64.b64encode(gzip.compress(data, 6, mtime=0)).decode(), {"compression": "gzip"}
        else:
            source, extra = base64.b64encode(data).decode(), {}
        files.append({"path": "/opt/ledger-api/" + script.name, "mode": 493, "contents": {"source": "data:;base64," + source, **extra}})
    units = []
    for name in UNITS:
        body = render(BOOT / "files" / (name + ".tpl"))
        if compact:
            files.append({"path": "/etc/systemd/system/" + name, "mode": 420, "contents": {"source": "data:;base64," + base64.b64encode(gzip.compress(strip(body).encode(), 6, mtime=0)).decode(), "compression": "gzip"}})
            if name != "ledger-api-refresh.service":
                units.append({"name": name, "enabled": True})
        else:
            units.append({"name": name, "enabled": True, "contents": body})
    units += [{"name": "update-engine.service", "mask": True}, {"name": "locksmithd.service", "mask": True}]
    config = {
        "ignition": {"version": "3.4.0"},
        "storage": {"directories": [{"path": p, "mode": 493} for p in ["/etc/ledger-api", "/etc/ledger-api/secrets", "/opt/ledger-api"]], "files": files},
        "systemd": {"units": units},
    }
    return len(json.dumps(config, separators=(",", ":")).encode())


def test_without_the_two_steps_the_configuration_is_over_the_limit_which_is_why_they_exist():
    plain = ignition(compact=False)
    assert plain > EC2_LIMIT, plain
    assert plain > 19_000, plain  # the 19,362 that tofu refused was before report.sh, and this is a little longer than real


def test_with_every_step_on_it_fits_with_room_to_spare():
    compact = ignition(compact=True)
    assert compact < OUR_LIMIT < EC2_LIMIT, compact


def test_the_module_does_both_steps_and_marks_the_files_as_compressed():
    main = (BOOT / "main.tf").read_text()
    assert "base64gzip(v)" in main and "base64encode(v)" not in main
    assert 'compression = "gzip"' in main
    assert 'if !startswith(trimspace(line), "#")' in main
    for unit in ["managed_role", "migrate", "api", "refresh", "timer"]:
        assert f"local.unit_data_url.{unit}" in main
        assert f"local.unit_contents.{unit}" not in main.split("systemd = {")[1], "a unit's text must not also be in the units list"
    # Every unit goes through the one comment-stripping local, so none can be added that skips it.
    assert main.count("contents = templatefile") == 0 or "unit_text" in main


def test_stripping_comments_cannot_change_a_unit_because_none_has_a_line_that_continues_onto_a_comment():
    for name in UNITS:
        lines = render(BOOT / "files" / (name + ".tpl")).split("\n")
        for before, line in zip(lines, lines[1:]):
            if line.lstrip().startswith("#"):
                assert not before.rstrip().endswith("\\"), f"{name}: a comment follows a continued line"


def test_the_scripts_keep_their_first_line_because_they_are_compressed_not_stripped():
    for script in SCRIPTS:
        assert script.read_text().startswith("#!/usr/bin/env bash"), script.name
