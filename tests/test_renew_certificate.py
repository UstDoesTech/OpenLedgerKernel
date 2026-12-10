"""I-06c: the script that issues and renews the Azure front's certificate (D-31), run against stand-in tools.

The tools (az, certbot) are small scripts on the PATH that record what they were asked. openssl is real, so
the certificate dates and the PFX are real. Nothing here touches a network or a cloud."""
import base64
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "renew_certificate.py"

NAME = "page.example.org"
VAULT = "kv-example-vault"
SECRET = "ledger-uk-azure-api-certificate"
API = "ledger-uk-azure-api"
TOKEN = "cf-token-VALUE-1234567890"
EMAIL = "owner@example.org"

AZ = r'''#!/usr/bin/env python3
import os, sys, shutil
log = os.environ["STUB_LOG"]
args = sys.argv[1:]
open(log, "a").write("az " + " ".join(args) + "\n")
if args[:3] == ["keyvault", "secret", "list"]:
    if open(os.environ["STUB_SECRET"]).read().strip():
        print(args[args.index("--query") + 1].split("'")[1])
elif args[:3] == ["keyvault", "secret", "show"]:
    if args[args.index("--name") + 1] == os.environ.get("STUB_API_NAME"):
        print(open(os.environ["STUB_API_SECRET"]).read().strip())
    else:
        print(open(os.environ["STUB_SECRET"]).read().strip())
elif args[:3] == ["keyvault", "secret", "set"]:
    shutil.copy(args[args.index("--file") + 1], os.environ["STUB_API_WRITTEN"])
    print("THE-API-SECRET-THAT-AZ-WOULD-PRINT")
elif args[:3] == ["keyvault", "certificate", "import"]:
    shutil.copy(args[args.index("--file") + 1], os.environ["STUB_WRITTEN"])
    print("THE-CERTIFICATE-DETAILS-THAT-AZ-WOULD-PRINT")
else:
    sys.exit(9)
'''

CERTBOT = r'''#!/usr/bin/env python3
import os, subprocess, sys, stat
args = sys.argv[1:]
open(os.environ["STUB_LOG"], "a").write("certbot " + " ".join(args) + "\n")
creds = args[args.index("--dns-cloudflare-credentials") + 1]
mode = stat.S_IMODE(os.stat(creds).st_mode)
open(os.environ["STUB_LOG"], "a").write("credentials-mode %o has-token %s\n" % (mode, os.environ["STUB_TOKEN"] in open(creds).read()))
print("certbot says: " + os.environ["STUB_TOKEN"])
if os.environ.get("STUB_CERTBOT_FAILS"):
    sys.exit(1)
if "--dry-run" not in args:
    live = os.path.join(args[args.index("--config-dir") + 1], "live", args[args.index("--domain") + 1])
    os.makedirs(live)
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "90",
                    "-subj", "/CN=stand-in", "-keyout", live + "/privkey.pem", "-out", live + "/fullchain.pem"], check=True, capture_output=True)
'''


def certificate_secret(days, dir_):
    """A base-64 PFX with no password whose certificate ends in `days` days."""
    key, crt, pfx = dir_ / "k.pem", dir_ / "c.pem", dir_ / "c.pfx"
    subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", str(days),
                    "-subj", "/CN=existing", "-keyout", str(key), "-out", str(crt)], check=True, capture_output=True)
    subprocess.run(["openssl", "pkcs12", "-export", "-inkey", str(key), "-in", str(crt), "-out", str(pfx), "-passout", "pass:"], check=True, capture_output=True)
    return base64.b64encode(pfx.read_bytes()).decode()


@pytest.fixture
def world(tmp_path):
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, body in (("az", AZ), ("certbot", CERTBOT)):
        (bin_ / name).write_text(body)
        (bin_ / name).chmod(0o755)
    tmp = tmp_path / "tmp"
    tmp.mkdir()
    secret = tmp_path / "secret"
    secret.write_text("")
    env = {
        **os.environ,
        "PATH": f"{bin_}:{os.environ['PATH']}",
        "TMPDIR": str(tmp),
        "STUB_LOG": str(tmp_path / "log"),
        "STUB_SECRET": str(secret),
        "STUB_WRITTEN": str(tmp_path / "written"),
        "STUB_API_NAME": API,
        "STUB_API_SECRET": str(tmp_path / "api-secret"),
        "STUB_API_WRITTEN": str(tmp_path / "api-written"),
        "STUB_TOKEN": TOKEN,
        "PUBLIC_NAME": NAME, "VAULT_NAME": VAULT, "SECRET_NAME": SECRET, "ACME_EMAIL": EMAIL, "CF_DNS_TOKEN": TOKEN, "MODE": "renew",
    }
    (tmp_path / "log").write_text("")

    def go(**changes):
        e = {**env, **changes}
        return subprocess.run([sys.executable, "-I", str(SCRIPT)], env=e, capture_output=True, text=True)

    go.tmp = tmp
    go.log = lambda: (tmp_path / "log").read_text()
    go.written = tmp_path / "written"
    go.api_written = tmp_path / "api-written"
    go.set_api_secret = lambda text: (tmp_path / "api-secret").write_text(text)
    go.set_secret = lambda text: secret.write_text(text)
    go.path = tmp_path
    return go


def test_a_setting_that_is_wrong_stops_the_run_and_names_the_setting_not_its_value(world):
    for key, bad in [("PUBLIC_NAME", "*.example.org"), ("VAULT_NAME", "x"), ("SECRET_NAME", "a b"), ("ACME_EMAIL", "nobody"),
                     ("CF_DNS_TOKEN", "two words"), ("MODE", "production"), ("RENEW_BEFORE_DAYS", "3")]:
        done = world(**{key: bad})
        assert done.returncode == 2 and key in done.stdout and bad not in done.stdout + done.stderr, key
    assert world.log() == "", "no tool ran"


def test_with_no_certificate_in_the_vault_it_asks_the_production_authority_and_imports_a_pfx(world):
    done = world()
    assert done.returncode == 0, done.stdout + done.stderr
    log = world.log()
    assert "certbot certonly" in log and "https://acme-v02.api.letsencrypt.org/directory" in log
    assert "--dry-run" not in log and "staging" not in log
    assert "--dns-cloudflare" in log and f"--domain {NAME}" in log
    assert "az keyvault certificate import" in log and "az keyvault secret set" not in log
    assert f"--name {SECRET}" in log and "--file" in log
    pfx = world.path / "back.pfx"
    pfx.write_bytes(world.written.read_bytes())
    read = subprocess.run(["openssl", "pkcs12", "-in", str(pfx), "-nodes", "-passin", "pass:"], capture_output=True, text=True)
    assert read.returncode == 0 and "BEGIN CERTIFICATE" in read.stdout and "PRIVATE KEY" in read.stdout, "a PFX with no password"
    assert done.stdout.strip() == "certificate: renewed and written"


def test_a_certificate_with_plenty_of_time_left_is_left_alone(world):
    world.set_secret(certificate_secret(90, world.path))
    done = world()
    assert done.returncode == 0 and done.stdout.startswith("certificate: nothing to do, days_left=")
    assert "certbot" not in world.log() and "secret set" not in world.log()
    assert not world.written.exists()


def test_a_certificate_near_its_end_is_renewed(world):
    world.set_secret(certificate_secret(10, world.path))
    done = world()
    assert done.returncode == 0 and "renewed and written, days_left_before=" in done.stdout
    assert world.written.exists()


def test_the_window_is_a_setting_with_limits(world):
    world.set_secret(certificate_secret(20, world.path))
    assert "nothing to do" in world(RENEW_BEFORE_DAYS="15").stdout
    assert "renewed" in world(RENEW_BEFORE_DAYS="25").stdout


def test_something_that_is_not_a_certificate_counts_as_none(world):
    world.set_secret("not base 64 at all !!")
    done = world()
    assert done.returncode == 0 and "renewed and written" in done.stdout


def test_check_mode_proves_the_whole_path_against_staging_and_saves_and_writes_nothing(world):
    done = world(MODE="check")
    assert done.returncode == 0 and done.stdout.strip() == "certificate: check passed, nothing was saved or written"
    log = world.log()
    assert "--dry-run" in log and "https://acme-staging-v02.api.letsencrypt.org/directory" in log
    assert "acme-v02.api" not in log
    assert "secret set" not in log and not world.written.exists()
    # Even when the vault holds a good certificate, a check still asks, so it proves the path.
    world.set_secret(certificate_secret(90, world.path))
    before = world.log().count("certbot certonly")
    assert "check passed" in world(MODE="check").stdout
    assert world.log().count("certbot certonly") == before + 1


def test_the_token_is_in_a_private_file_and_never_an_argument(world):
    world()
    log = world.log()
    assert "credentials-mode 600 has-token True" in log
    assert TOKEN not in "".join(line for line in log.splitlines() if line.startswith(("az ", "certbot ")))


def test_nothing_the_tools_say_reaches_the_log(world):
    done = world()
    out = done.stdout + done.stderr
    for secret in (NAME, VAULT, SECRET, TOKEN, EMAIL, "THE-SECRET-VALUE", "THE-API-SECRET", "certbot says", "BEGIN"):
        assert secret not in out, secret
    assert len(done.stdout.strip().splitlines()) == 1


def test_a_failed_step_is_named_and_leaks_nothing_and_leaves_no_files(world):
    done = world(STUB_CERTBOT_FAILS="1")
    assert done.returncode == 1 and done.stdout.strip() == "::error::certificate: the step certbot failed"
    assert TOKEN not in done.stdout + done.stderr
    assert not world.written.exists()
    assert list(world.tmp.iterdir()) == [], "the private directory is removed, even on failure"


def test_the_private_directory_is_removed_after_a_good_run_too(world):
    world()
    assert list(world.tmp.iterdir()) == []


def test_the_script_has_no_way_to_print_what_it_handles():
    import ast

    text = SCRIPT.read_text()
    tree = ast.parse(text)
    prints = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "print"]
    assert len(prints) == 5, "the fixed lines only: a bad setting, nothing to do, a check, a renewal, a failed step"
    for call in prints:
        assert isinstance(call.args[0], (ast.Constant, ast.JoinedStr)), "a fixed text, with at most a step name or a count in it"
    code = text.split('"""')[2]
    for forbidden in ("shell=True", "capture_output", "check_output", "logging"):
        assert forbidden not in code
    assert "os.O_EXCL, 0o600" in text


# ---- S-16e: the public pair is kept in the Azure API secret --------------------------------------

OTHER_FILES = {"db.conn": "host=x", "server.crt": "CELL-CERT", "tokens.json": "[]"}


def test_without_an_api_secret_name_the_api_secret_is_never_touched(world):
    done = world()
    assert done.returncode == 0 and "keyvault secret show" not in world.log().replace("--name " + SECRET, "")
    assert not world.api_written.exists()
    assert done.stdout.strip() == "certificate: renewed and written"


def test_a_renewal_adds_the_chain_and_key_and_leaves_every_other_file_as_it_was(world):
    import json
    world.set_api_secret(json.dumps(OTHER_FILES))
    done = world(API_SECRET_NAME=API)
    assert done.returncode == 0, done.stdout + done.stderr
    assert done.stdout.strip() == "certificate: renewed and written, api_secret=updated"
    got = json.loads(world.api_written.read_text())
    assert {k: got[k] for k in OTHER_FILES} == OTHER_FILES
    assert "BEGIN CERTIFICATE" in got["public.crt"] and "PRIVATE KEY" not in got["public.crt"]
    assert "PRIVATE KEY" in got["public.key"] and "BEGIN CERTIFICATE" not in got["public.key"]
    # The pair is the one that went into the certificate, and the key matches the certificate.
    pfx = world.path / "back.pfx"
    pfx.write_bytes(world.written.read_bytes())
    pem = subprocess.run(["openssl", "pkcs12", "-in", str(pfx), "-nokeys", "-passin", "pass:"], capture_output=True, text=True).stdout
    assert got["public.crt"].strip() in pem.replace("\r", "")


def test_a_run_with_nothing_to_renew_still_fills_a_secret_that_lacks_the_pair_and_then_leaves_it(world):
    import json
    world.set_secret(certificate_secret(90, world.path))
    world.set_api_secret(json.dumps(OTHER_FILES))
    first = world(API_SECRET_NAME=API)
    assert first.stdout.strip().endswith("api_secret=updated"), first.stdout + first.stderr
    assert "certbot" not in world.log()
    world.set_api_secret(world.api_written.read_text())
    world.api_written.unlink()
    second = world(API_SECRET_NAME=API)
    assert second.stdout.strip().endswith("api_secret=unchanged")
    assert not world.api_written.exists(), "no new version when nothing changed"


def test_a_secret_that_is_not_a_set_of_files_is_never_overwritten(world):
    world.set_api_secret("[1, 2]")
    done = world(API_SECRET_NAME=API)
    assert done.returncode == 1 and "read-api-secret" in done.stdout
    assert not world.api_written.exists()
    world.set_api_secret("not json at all")
    done = world(API_SECRET_NAME=API)
    assert done.returncode == 1 and not world.api_written.exists()


def test_check_mode_never_writes_the_api_secret(world):
    import json
    world.set_api_secret(json.dumps(OTHER_FILES))
    done = world(API_SECRET_NAME=API, MODE="check")
    assert done.returncode == 0 and not world.api_written.exists()


def test_the_api_secret_name_is_checked_and_nothing_the_tools_say_reaches_the_log(world):
    import json
    done = world(API_SECRET_NAME="a b")
    assert done.returncode == 2 and "API_SECRET_NAME" in done.stdout and "a b" not in done.stdout + done.stderr
    world.set_api_secret(json.dumps(OTHER_FILES))
    done = world(API_SECRET_NAME=API)
    said = done.stdout + done.stderr
    for secret in ("BEGIN", "PRIVATE", "CELL-CERT", "host=x", "THE-API-SECRET", API):
        assert secret not in said, secret
