#!/usr/bin/env python3
"""Issue or renew the public certificate for the Azure front and write it to its Key Vault secret (I-06c, D-31).

Run by the renew-certificate workflow. The repository is public, so this prints one line of counts and nothing
else: never the name, the vault, the secret, an address, the token, a certificate or a key. Everything the
tools say stays in files under one private directory that is removed at the end, even on failure.

What it does:
  1. Reads the secret now in the vault and finds how many days its certificate has left. A secret that holds
     the placeholder, or anything that is not a certificate, counts as no certificate.
  2. In `renew` mode, stops there if the certificate has more than RENEW_BEFORE_DAYS days left.
  3. Asks the certificate authority for a certificate with certbot, proving the name with a DNS record at
     Cloudflare. In `check` mode it uses the authority's staging service with --dry-run, so it proves the whole
     path and saves and writes nothing. In `renew` mode it uses the production service.
  4. In `renew` mode, makes a PFX with no password, in base 64, and writes it as a new version of the secret.
     The gateway reads the new version by itself.

Environment (all required unless said):
  PUBLIC_NAME        the name the certificate is for
  VAULT_NAME         the Key Vault
  SECRET_NAME        the secret in it (the api layer's front_azure output)
  ACME_EMAIL         the contact address the authority keeps
  CF_DNS_TOKEN       a Cloudflare token that may edit DNS records in the one zone, and nothing else
  MODE               check or renew
  RENEW_BEFORE_DAYS  optional, 7 to 60, default 30

Exit codes: 0 done (including "nothing to do"), 1 a step failed (the line names the step), 2 bad settings.
"""
import base64
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

PLACEHOLDER = "e30="  # what OpenTofu puts in the secret: "{}" in base 64
NAME = re.compile(r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
VAULT = re.compile(r"^[A-Za-z][A-Za-z0-9-]{1,22}[A-Za-z0-9]$")
SECRET = re.compile(r"^[A-Za-z0-9-]{1,127}$")
EMAIL = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
STAGING = "https://acme-staging-v02.api.letsencrypt.org/directory"
PRODUCTION = "https://acme-v02.api.letsencrypt.org/directory"


class Failed(Exception):
    def __init__(self, step):
        super().__init__(step)
        self.step = step


def settings(env):
    """The settings, or the name of the first one that is wrong. Never the value."""
    values = {k: env.get(k, "") for k in ("PUBLIC_NAME", "VAULT_NAME", "SECRET_NAME", "ACME_EMAIL", "CF_DNS_TOKEN", "MODE")}
    checks = {
        "PUBLIC_NAME": lambda v: NAME.match(v),
        "VAULT_NAME": lambda v: VAULT.match(v),
        "SECRET_NAME": lambda v: SECRET.match(v),
        "ACME_EMAIL": lambda v: EMAIL.match(v),
        "CF_DNS_TOKEN": lambda v: v and not re.search(r"[\s\x00-\x1f]", v),
        "MODE": lambda v: v in ("check", "renew"),
    }
    for key, ok in checks.items():
        if not ok(values[key]):
            return None, key
    days = env.get("RENEW_BEFORE_DAYS", "") or "30"
    if not re.fullmatch(r"\d{1,2}", days) or not 7 <= int(days) <= 60:
        return None, "RENEW_BEFORE_DAYS"
    values["RENEW_BEFORE_DAYS"] = int(days)
    return values, None


def run(step, args, work, stdin_path=None, stdout_path=None):
    """Run a tool with everything it says sent to files, so that nothing reaches the log."""
    out = Path(stdout_path) if stdout_path else work / f"{step}.out"
    err = work / f"{step}.err"
    with open(out, "wb") as o, open(err, "wb") as e:
        stdin = open(stdin_path, "rb") if stdin_path else subprocess.DEVNULL
        try:
            done = subprocess.run(args, stdin=stdin, stdout=o, stderr=e, check=False)
        finally:
            if stdin_path:
                stdin.close()
    if done.returncode != 0:
        raise Failed(step)
    return out


def days_left(values, work):
    """Days until the certificate now in the secret ends, or None if it holds none."""
    out = work / "current.b64"
    try:
        run("read-secret", ["az", "keyvault", "secret", "show", "--vault-name", values["VAULT_NAME"], "--name", values["SECRET_NAME"],
                            "--query", "value", "-o", "tsv", "--only-show-errors"], work, stdout_path=out)
    except Failed:
        raise Failed("read-secret")
    text = out.read_text().strip()
    if not text or text == PLACEHOLDER:
        return None
    try:
        pfx = work / "current.pfx"
        pfx.write_bytes(base64.b64decode(text, validate=True))
        run("read-certificate", ["openssl", "pkcs12", "-in", str(pfx), "-nokeys", "-passin", "pass:"], work, stdout_path=work / "current.pem")
        run("read-end", ["openssl", "x509", "-in", str(work / "current.pem"), "-noout", "-enddate"], work)
    except (ValueError, Failed):
        return None  # not a certificate: treat it as none, so a real one is made
    match = re.search(r"notAfter=(.+)", (work / "read-end.out").read_text())
    if not match:
        return None
    ends = datetime.strptime(match.group(1).strip(), "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
    return (ends - datetime.now(timezone.utc)).days


def ask_authority(values, work):
    credentials = work / "cloudflare.ini"
    fd = os.open(credentials, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f"dns_cloudflare_api_token = {values['CF_DNS_TOKEN']}\n")
    check = values["MODE"] == "check"
    args = [
        "certbot", "certonly", "--non-interactive", "--agree-tos", "--no-eff-email",
        "--email", values["ACME_EMAIL"],
        "--dns-cloudflare", "--dns-cloudflare-credentials", str(credentials),
        "--dns-cloudflare-propagation-seconds", "60",
        "--domain", values["PUBLIC_NAME"],
        "--key-type", "ecdsa",
        "--config-dir", str(work / "config"), "--work-dir", str(work / "work"), "--logs-dir", str(work / "logs"),
        "--server", STAGING if check else PRODUCTION,
    ]
    if check:
        args.append("--dry-run")
    run("certbot", args, work)
    return work / "config" / "live" / values["PUBLIC_NAME"]


def write_secret(values, live, work):
    pfx = work / "new.pfx"
    run("make-pfx", ["openssl", "pkcs12", "-export", "-inkey", str(live / "privkey.pem"), "-in", str(live / "fullchain.pem"),
                     "-out", str(pfx), "-passout", "pass:"], work)
    encoded = work / "new.b64"
    fd = os.open(encoded, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(base64.b64encode(pfx.read_bytes()).decode("ascii"))
    # The command prints the secret's value, so what it says goes to a file.
    run("write-secret", ["az", "keyvault", "secret", "set", "--vault-name", values["VAULT_NAME"], "--name", values["SECRET_NAME"],
                         "--file", str(encoded), "--encoding", "ascii", "--content-type", "application/x-pkcs12", "-o", "none", "--only-show-errors"], work)


def main(env=None):
    env = os.environ if env is None else env
    values, bad = settings(env)
    if values is None:
        print(f"::error::the setting {bad} is missing or not valid")
        return 2
    work = Path(tempfile.mkdtemp(prefix="renew-"))
    os.chmod(work, 0o700)
    try:
        left = days_left(values, work)
        if values["MODE"] == "renew" and left is not None and left > values["RENEW_BEFORE_DAYS"]:
            print(f"certificate: nothing to do, days_left={left}")
            return 0
        live = ask_authority(values, work)
        if values["MODE"] == "check":
            print("certificate: check passed, nothing was saved or written")
            return 0
        write_secret(values, live, work)
        before = "" if left is None else f", days_left_before={left}"
        print(f"certificate: renewed and written{before}")
        return 0
    except Failed as failure:
        print(f"::error::certificate: the step {failure.step} failed")
        return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
