#!/usr/bin/env python3
"""Issue or renew the public certificate for the Azure front and import it into its Key Vault certificate (I-06c, D-31, S-16c).

Run by the renew-certificate workflow. The repository is public, so this prints one line of counts and nothing
else: never the name, the vault, the secret, an address, the token, a certificate or a key. Everything the
tools say stays in files under one private directory that is removed at the end, even on failure.

What it does:
  1. Finds out whether the vault holds the certificate, and if it does, reads it and finds how many days it
     has left. A certificate that is not there, or whose value is not a certificate, counts as none. Front
     Door reads Key Vault certificates, and a certificate's value is also kept as a secret of the same name,
     so the script reads it through that secret.
  2. In `renew` mode, stops there if the certificate has more than RENEW_BEFORE_DAYS days left.
  3. Asks the certificate authority for a certificate with certbot, proving the name with a DNS record at
     Cloudflare. In `check` mode it uses the authority's staging service with --dry-run, so it proves the whole
     path and saves and writes nothing. In `renew` mode it uses the production service.
  4. In `renew` mode, makes a PFX with no password and imports it as a new version of the certificate.
     Front Door reads the new version by itself.

Environment (all required unless said):
  PUBLIC_NAME        the name the certificate is for
  VAULT_NAME         the Key Vault
  API_SECRET_NAME    optional: the Azure API secret in the same vault (the api layer's secret_ref, last part). When
                     set, the public certificate chain and key are also kept in it as public.crt and public.key
                     (S-16e, D-37), so the API can show them to Front Door. Unset leaves the API secret alone.
  SECRET_NAME        the certificate in it (the name the Front Door module is given as key_vault_certificate_name)
  ACME_EMAIL         the contact address the authority keeps
  CF_DNS_TOKEN       a Cloudflare token that may edit DNS records in the one zone, and nothing else
  MODE               check or renew
  RENEW_BEFORE_DAYS  optional, 7 to 60, default 30

Exit codes: 0 done (including "nothing to do"), 1 a step failed (the line names the step), 2 bad settings.
"""
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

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
    values = {k: env.get(k, "") for k in ("PUBLIC_NAME", "VAULT_NAME", "SECRET_NAME", "ACME_EMAIL", "CF_DNS_TOKEN", "MODE", "API_SECRET_NAME")}
    checks = {
        "PUBLIC_NAME": lambda v: NAME.match(v),
        "VAULT_NAME": lambda v: VAULT.match(v),
        "SECRET_NAME": lambda v: SECRET.match(v),
        "ACME_EMAIL": lambda v: EMAIL.match(v),
        "CF_DNS_TOKEN": lambda v: v and not re.search(r"[\s\x00-\x1f]", v),
        "MODE": lambda v: v in ("check", "renew"),
        "API_SECRET_NAME": lambda v: v == "" or SECRET.match(v),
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
    listed = work / "listed.txt"
    run("find-certificate", ["az", "keyvault", "secret", "list", "--vault-name", values["VAULT_NAME"],
                             "--query", f"[?name=='{values['SECRET_NAME']}'].name", "-o", "tsv", "--only-show-errors"], work, stdout_path=listed)
    if not listed.read_text().strip():
        return None  # nothing is there yet, so the first one is made
    out = work / "current.b64"
    try:
        run("read-secret", ["az", "keyvault", "secret", "show", "--vault-name", values["VAULT_NAME"], "--name", values["SECRET_NAME"],
                            "--query", "value", "-o", "tsv", "--only-show-errors"], work, stdout_path=out)
    except Failed:
        raise Failed("read-secret")
    text = out.read_text().strip()
    if not text:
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


def import_certificate(values, live, work):
    pfx = work / "new.pfx"
    run("make-pfx", ["openssl", "pkcs12", "-export", "-inkey", str(live / "privkey.pem"), "-in", str(live / "fullchain.pem"),
                     "-out", str(pfx), "-passout", "pass:"], work)
    # The command prints the certificate's details, so what it says goes to a file, and -o none keeps it short.
    run("import-certificate", ["az", "keyvault", "certificate", "import", "--vault-name", values["VAULT_NAME"], "--name", values["SECRET_NAME"],
                               "--file", str(pfx), "-o", "none", "--only-show-errors"], work)


def pem_blocks(text, kind):
    return re.findall(rf"-----BEGIN {kind}-----.*?-----END {kind}-----", text, re.S)


def keep_public_pair(values, pfx, work):
    """Keeps the PFX's chain and key in the API secret as public.crt and public.key. The secret is a JSON
    object of files, and every other entry is written back exactly as it was. Nothing is written when the two
    are already there, so a weekly run makes no new version. Returns "updated" or "unchanged"."""
    run("read-chain", ["openssl", "pkcs12", "-in", str(pfx), "-nokeys", "-passin", "pass:"], work, stdout_path=work / "chain.txt")
    run("read-key", ["openssl", "pkcs12", "-in", str(pfx), "-nocerts", "-nodes", "-passin", "pass:"], work, stdout_path=work / "key.txt")
    chain = "\n".join(pem_blocks((work / "chain.txt").read_text(), "CERTIFICATE")) + "\n"
    keys = [b for kind in ("PRIVATE KEY", "EC PRIVATE KEY", "RSA PRIVATE KEY") for b in pem_blocks((work / "key.txt").read_text(), kind)]
    if len(keys) != 1 or chain.strip() == "":
        raise Failed("read-public-pair")
    key = keys[0] + "\n"
    current = work / "api-secret.json"
    run("read-api-secret", ["az", "keyvault", "secret", "show", "--vault-name", values["VAULT_NAME"], "--name", values["API_SECRET_NAME"],
                            "--query", "value", "-o", "tsv", "--only-show-errors"], work, stdout_path=current)
    try:
        entries = json.loads(current.read_text() or "{}")
    except ValueError:
        raise Failed("read-api-secret")
    if not isinstance(entries, dict):
        raise Failed("read-api-secret")  # never overwrite what is not a set of files
    if entries.get("public.crt") == chain and entries.get("public.key") == key:
        return "unchanged"
    entries["public.crt"], entries["public.key"] = chain, key
    new = work / "api-secret-new.json"
    fd = os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(entries, f)
    # The command prints the secret's value, so what it says goes to a file.
    run("write-api-secret", ["az", "keyvault", "secret", "set", "--vault-name", values["VAULT_NAME"], "--name", values["API_SECRET_NAME"],
                             "--file", str(new), "--encoding", "utf-8", "-o", "none", "--only-show-errors"], work)
    return "updated"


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
            note = ""
            if values["API_SECRET_NAME"]:
                note = f", api_secret={keep_public_pair(values, work / 'current.pfx', work)}"
            print(f"certificate: nothing to do, days_left={left}{note}")
            return 0
        live = ask_authority(values, work)
        if values["MODE"] == "check":
            print("certificate: check passed, nothing was saved or written")
            return 0
        import_certificate(values, live, work)
        before = "" if left is None else f", days_left_before={left}"
        after = f", api_secret={keep_public_pair(values, work / 'new.pfx', work)}" if values["API_SECRET_NAME"] else ""
        print(f"certificate: renewed and written{before}{after}")
        return 0
    except Failed as failure:
        print(f"::error::certificate: the step {failure.step} failed")
        return 1
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
