#!/usr/bin/env python3
"""Fetches the public CA bundle for each managed database, for the rotation's manifest (K-24f).

Usage: fetch_database_ca.py <cells outputs.json> <output directory> [<Google Cloud project> <access token file>]

For each cloud whose cell is managed, it downloads that cloud's published bundle (Azure's roots one by one, each
checked against its published thumbprint), checks that it holds certificates and nothing else, and writes `<cloud>.pem` in the output directory. A self-hosted cell
gets nothing. The bundle is public, not a secret. This prints only how many bundles it wrote.
"""
import base64
import binascii
import hashlib
import json
import os
import re
import sys
import urllib.request

# The cloud's own published address for the bundle that signs its managed database's certificate.
# Amazon has one bundle for each region. Azure publishes its roots one by one (below). Cloud SQL
# signs with a certificate authority of each instance, so it has no fixed address.
# Amazon's global bundle holds over a hundred certificates, which is more than a secret can hold
# (AWS Secrets Manager: 65,536 bytes), so the cell's own region's bundle is used instead.
REGIONAL = {
    "aws": "https://truststore.pki.rds.amazonaws.com/{region}/{region}-bundle.pem",
}
BUNDLES = REGIONAL
# The roots Microsoft publishes for Azure (Azure Certificate Authority details), each with the SHA-1
# thumbprint it lists. They are the roots Azure Database for PostgreSQL flexible server chains to.
# Microsoft rotates intermediates and not these roots, and a download that does not match its
# thumbprint is refused, so a changed or tampered file stops the run. The files are DER.
AZURE_ROOTS = (
    ("DigiCert Global Root CA", "https://cacerts.digicert.com/DigiCertGlobalRootCA.crt", "a8985d3a65e5e5c4b2d7d66d40c6dd2fb19c5436"),
    ("DigiCert Global Root G2", "https://cacerts.digicert.com/DigiCertGlobalRootG2.crt", "df3c24f9bfd666761b268073fe06d1cc8d4f82a4"),
    (
        "Microsoft RSA Root Certificate Authority 2017",
        "https://www.microsoft.com/pkiops/certs/Microsoft%20RSA%20Root%20Certificate%20Authority%202017.crt",
        "73a5e64a3bff8316ff0edccc618a906e4eae4d74",
    ),
)
REGION = re.compile(r"\.([a-z]{2}(?:-[a-z]+)+-[0-9]+)\.rds\.amazonaws\.com\.?$")
# The bundle goes into the API secret with the other files. Secrets Manager holds 65,536 bytes in all and
# Key Vault holds 25 KB, so a bundle larger than this is refused before it is written anywhere.
MAX_BUNDLE = 20_000
LIMIT = 1_000_000
BLOCK = re.compile(r"-----BEGIN CERTIFICATE-----\s+([A-Za-z0-9+/=\s]+?)\s*-----END CERTIFICATE-----")


def fetch_bytes(url: str, token: str | None = None) -> bytes:
    if not url.startswith("https://"):
        raise SystemExit("a CA bundle comes over https only")
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"} if token else {})
    with urllib.request.urlopen(request, timeout=30) as reply:  # noqa: S310 (https only, fixed addresses)
        data = reply.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise SystemExit("a CA bundle is larger than a CA bundle should be")
    return data


def fetch(url: str) -> str:
    return fetch_bytes(url).decode("ascii", "strict")


def der_of(data: bytes) -> bytes:
    """One certificate's DER, from a download that is DER or one PEM block, else a refusal."""
    if data.lstrip().startswith(b"-----BEGIN"):
        blocks = BLOCK.findall(data.decode("ascii", "strict"))
        if len(blocks) != 1:
            raise SystemExit("a downloaded root is not one certificate")
        try:
            data = base64.b64decode("".join(blocks[0].split()), validate=True)
        except binascii.Error:
            raise SystemExit("a downloaded root is not base64") from None
    if not data.startswith(b"\x30"):
        raise SystemExit("a downloaded root is not a certificate")
    return data


def pem_of(der: bytes) -> str:
    body = base64.b64encode(der).decode("ascii")
    lines = [body[i : i + 64] for i in range(0, len(body), 64)]
    return "-----BEGIN CERTIFICATE-----\n" + "\n".join(lines) + "\n-----END CERTIFICATE-----\n"


def azure_bundle() -> str:
    """Azure's roots, each checked against the thumbprint Microsoft publishes, as one PEM bundle."""
    out = []
    for _name, url, thumbprint in AZURE_ROOTS:
        der = der_of(fetch_bytes(url))
        if hashlib.sha1(der).hexdigest() != thumbprint:  # noqa: S324 (a published identifier, not a defence on its own)
            raise SystemExit("a downloaded Azure root does not match its published thumbprint")
        out.append(pem_of(der))
    return "".join(out)


GCP_PROJECT = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
GCP_INSTANCE = re.compile(r"^[a-z][a-z0-9-]{0,97}$")
GCP_TOKEN = re.compile(r"^[A-Za-z0-9._~+/=-]{20,4096}$")
SQLADMIN = "https://sqladmin.googleapis.com/v1/projects/{project}/instances/{instance}"


def gcp_bundle(project: str, token_file: str, instance: object) -> str:
    """The instance's own server CA, read through the Cloud SQL Admin API with the run's access token.
    The token is read from a file, goes only in the request's header, and is quoted nowhere."""
    if not GCP_PROJECT.match(project) or not isinstance(instance, str) or not GCP_INSTANCE.match(instance):
        raise SystemExit("a managed database in gcp has no project or instance name this run can read a CA from")
    with open(token_file) as f:
        token = f.read().strip()
    if not GCP_TOKEN.match(token):
        raise SystemExit("the access token file does not hold an access token")
    reply = fetch_bytes(SQLADMIN.format(project=project, instance=instance), token)
    try:
        cert = json.loads(reply.decode("utf-8"))["serverCaCert"]["cert"]
    except (ValueError, KeyError, TypeError):
        raise SystemExit("the instance's reply holds no server CA certificate") from None
    if not isinstance(cert, str):
        raise SystemExit("the instance's reply holds no server CA certificate")
    return cert


def check(pem: str) -> str:
    """The bundle if it is certificates and whitespace only, else a refusal that quotes nothing."""
    rest = BLOCK.sub("", pem)
    blocks = BLOCK.findall(pem)
    if not blocks or rest.strip():
        raise SystemExit("a CA bundle holds something that is not a certificate")
    for body in blocks:
        try:
            der = base64.b64decode("".join(body.split()), validate=True)
        except binascii.Error:
            raise SystemExit("a CA bundle holds a certificate that is not base64") from None
        if not der.startswith(b"\x30"):
            raise SystemExit("a CA bundle holds a certificate that is not DER")
    pem = pem if pem.endswith("\n") else pem + "\n"
    if len(pem.encode("ascii")) > MAX_BUNDLE:
        raise SystemExit("a CA bundle is too large to be kept in the API secret")
    return pem


def url_for(cloud: str, cell: dict) -> str:
    """The address of the bundle for this cell. AWS gives its region in the database's host name."""
    template = REGIONAL[cloud]
    if "{region}" not in template:
        return template
    found = REGION.search(str(cell.get("host") or ""))
    if not found:
        raise SystemExit(f"a managed database in {cloud} has no host this run can read a region from")
    return template.format(region=found.group(1))


def main(argv: list[str]) -> int:
    if len(argv) not in (3, 5):
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    with open(argv[1]) as f:
        cells = json.load(f).get("cells", {}).get("value")
    if not isinstance(cells, dict):
        raise SystemExit("the cells layer's outputs have no cells")
    out = argv[2]
    gcp = argv[3:5]
    written = 0
    for cloud in sorted(cells):
        if cells[cloud].get("kind") != "managed":
            continue
        if cloud == "azure":
            pem = check(azure_bundle())
        elif cloud in REGIONAL:
            pem = check(fetch(url_for(cloud, cells[cloud])))
        elif cloud == "gcp" and gcp:
            pem = check(gcp_bundle(gcp[0], gcp[1], cells[cloud].get("database_resource_id")))
        else:
            raise SystemExit(f"a managed database in {cloud} has no public CA bundle this run can fetch yet")
        os.makedirs(out, mode=0o700, exist_ok=True)
        with open(os.path.join(out, f"{cloud}.pem"), "w") as f:
            f.write(pem)
        written += 1
    print(f"database CA bundles: {written}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
