"""K-24f: the script that fetches a managed database's public CA bundle. No network: the download is
replaced by a function that returns what the test says."""
import base64
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("fetch_database_ca", ROOT / "scripts" / "fetch_database_ca.py")
ca = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ca)

DER = b"\x30\x03\x02\x01\x01"
GOOD = "-----BEGIN CERTIFICATE-----\n" + base64.b64encode(DER).decode() + "\n-----END CERTIFICATE-----\n"


HOST = "cell-001.cluster-abc123.eu-west-2.rds.amazonaws.com"


def cells(tmp_path, **kinds):
    path = tmp_path / "cells.json"
    path.write_text(json.dumps({"cells": {"value": {c: {"kind": k, "host": HOST} for c, k in kinds.items()}}}))
    return str(path)


def test_it_writes_a_bundle_for_each_managed_cell_and_nothing_for_a_self_hosted_one(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ca, "fetch", lambda url: GOOD * 2)
    out = tmp_path / "out"
    assert ca.main(["x", cells(tmp_path, aws="managed", azure="self_hosted", gcp="self_hosted"), str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == ["aws.pem"]
    assert (out / "aws.pem").read_text() == GOOD * 2
    assert capsys.readouterr().out.strip() == "database CA bundles: 1"


def test_a_run_with_no_managed_cell_fetches_nothing_and_makes_no_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(ca, "fetch", lambda url: pytest.fail("fetched"))
    out = tmp_path / "out"
    assert ca.main(["x", cells(tmp_path, aws="self_hosted", azure="self_hosted"), str(out)]) == 0
    assert not out.exists()


@pytest.mark.parametrize("cloud", ["gcp"])
def test_a_managed_database_in_a_cloud_with_no_fixed_bundle_is_refused_by_name_of_cloud_only(tmp_path, monkeypatch, cloud):
    monkeypatch.setattr(ca, "fetch", lambda url: pytest.fail("fetched"))
    monkeypatch.setattr(ca, "fetch_bytes", lambda url: pytest.fail("fetched"))
    with pytest.raises(SystemExit) as stop:
        ca.main(["x", cells(tmp_path, **{cloud: "managed"}), str(tmp_path / "out")])
    assert cloud in str(stop.value) and "no public CA bundle" in str(stop.value)


@pytest.mark.parametrize("bad", [
    "",
    "not a certificate",
    GOOD + "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n",
    GOOD + "stray text",
    "-----BEGIN CERTIFICATE-----\n!!!!\n-----END CERTIFICATE-----\n",
    "-----BEGIN CERTIFICATE-----\n" + base64.b64encode(b"plain text").decode() + "\n-----END CERTIFICATE-----\n",
])
def test_a_bundle_with_anything_but_certificates_is_refused_and_quoted_nowhere(bad):
    with pytest.raises(SystemExit) as stop:
        ca.check(bad)
    assert "PRIVATE" not in str(stop.value) and "stray" not in str(stop.value)


def test_only_https_and_a_small_download_are_accepted():
    with pytest.raises(SystemExit):
        ca.fetch("http://example.invalid/bundle.pem")
    assert all(u.startswith("https://") for u in ca.REGIONAL.values())
    assert ca.REGIONAL["aws"] == "https://truststore.pki.rds.amazonaws.com/{region}/{region}-bundle.pem"
    assert "global-bundle" not in (ROOT / "scripts" / "fetch_database_ca.py").read_text().replace("global bundle", "")


def test_it_asks_for_the_bundle_of_the_cells_own_region_and_never_the_global_one(tmp_path, monkeypatch):
    asked = []
    monkeypatch.setattr(ca, "fetch", lambda url: asked.append(url) or GOOD)
    assert ca.main(["x", cells(tmp_path, aws="managed"), str(tmp_path / "out")]) == 0
    assert asked == ["https://truststore.pki.rds.amazonaws.com/eu-west-2/eu-west-2-bundle.pem"]


@pytest.mark.parametrize("host", [None, "", "10.11.0.10", "db.example.com", "x.eu-west-2.rds.amazonaws.com.evil.example"])
def test_a_host_that_gives_no_region_is_refused_and_nothing_is_fetched(tmp_path, monkeypatch, host):
    monkeypatch.setattr(ca, "fetch", lambda url: pytest.fail("fetched"))
    path = tmp_path / "cells.json"
    path.write_text(json.dumps({"cells": {"value": {"aws": {"kind": "managed", "host": host}}}}))
    with pytest.raises(SystemExit) as stop:
        ca.main(["x", str(path), str(tmp_path / "out")])
    assert "no host this run can read a region from" in str(stop.value)


def test_a_bundle_too_big_for_the_secret_is_refused():
    """Amazon's global bundle has over a hundred certificates, about 150 KB, and Secrets Manager holds 65,536 bytes."""
    big = ("-----BEGIN CERTIFICATE-----\n" + base64.b64encode(b"\x30" + b"a" * 1500).decode() + "\n-----END CERTIFICATE-----\n") * 20
    assert len(big) > ca.MAX_BUNDLE
    with pytest.raises(SystemExit) as stop:
        ca.check(big)
    assert "too large" in str(stop.value)
    assert ca.check(GOOD) == GOOD
    assert ca.MAX_BUNDLE < 25_000 < 65_536


def test_the_script_reads_nothing_from_the_environment_and_runs_no_command():
    src = (ROOT / "scripts" / "fetch_database_ca.py").read_text()
    assert "os.environ" not in src and "getenv" not in src and "subprocess" not in src


# K-24g: Azure's roots, one by one, each checked against the thumbprint Microsoft publishes.

def roots(n=3):
    ders = [b"\x30\x03\x02\x01" + bytes([i]) for i in range(1, n + 1)]
    table = tuple((f"root {i}", f"https://roots.example/{i}.crt", hashlib.sha1(d).hexdigest()) for i, d in enumerate(ders, 1))
    return ders, table


def pem(der):
    return "-----BEGIN CERTIFICATE-----\n" + base64.b64encode(der).decode() + "\n-----END CERTIFICATE-----\n"


def test_a_managed_azure_cell_gets_every_published_root_in_one_bundle(tmp_path, monkeypatch, capsys):
    ders, table = roots()
    by_url = {u: d for (_, u, _), d in zip(table, ders)}
    asked = []
    monkeypatch.setattr(ca, "AZURE_ROOTS", table)
    monkeypatch.setattr(ca, "fetch_bytes", lambda url: asked.append(url) or by_url[url])
    monkeypatch.setattr(ca, "fetch", lambda url: pytest.fail("the AWS path was used"))
    out = tmp_path / "out"
    assert ca.main(["x", cells(tmp_path, aws="self_hosted", azure="managed", gcp="self_hosted"), str(out)]) == 0
    assert sorted(p.name for p in out.iterdir()) == ["azure.pem"]
    assert (out / "azure.pem").read_text() == "".join(pem(d) for d in ders)
    assert asked == [u for _, u, _ in table]
    assert capsys.readouterr().out.strip() == "database CA bundles: 1"


def test_a_root_that_does_not_match_its_published_thumbprint_stops_the_run_and_writes_nothing(tmp_path, monkeypatch):
    ders, table = roots()
    by_url = {u: d for (_, u, _), d in zip(table, ders)}
    by_url[table[1][1]] = b"\x30\x03\x02\x01\x63"  # a different certificate at the right address
    monkeypatch.setattr(ca, "AZURE_ROOTS", table)
    monkeypatch.setattr(ca, "fetch_bytes", lambda url: by_url[url])
    out = tmp_path / "out"
    with pytest.raises(SystemExit) as stop:
        ca.main(["x", cells(tmp_path, azure="managed"), str(out)])
    assert "thumbprint" in str(stop.value) and "root 2" not in str(stop.value)
    assert not out.exists()


@pytest.mark.parametrize("bad", [b"", b"not a certificate", b"-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n", pem(b"\x30\x01\x01").encode() * 2])
def test_a_download_that_is_not_one_certificate_is_refused_and_quoted_nowhere(bad):
    with pytest.raises(SystemExit) as stop:
        ca.der_of(bad)
    assert "PRIVATE" not in str(stop.value) and "not a certificate" not in str(stop.value).replace("is not a certificate", "")


def test_a_root_may_come_as_one_pem_block_as_well_as_der():
    der = b"\x30\x03\x02\x01\x07"
    assert ca.der_of(der) == der
    assert ca.der_of(pem(der).encode()) == der


def test_the_published_roots_are_https_addresses_of_microsoft_and_digicert_with_pinned_thumbprints():
    assert len(ca.AZURE_ROOTS) == 3
    for name, url, thumbprint in ca.AZURE_ROOTS:
        assert url.startswith(("https://cacerts.digicert.com/", "https://www.microsoft.com/pkiops/certs/")), name
        assert len(thumbprint) == 40 and thumbprint == thumbprint.lower() and int(thumbprint, 16) >= 0
    assert {n for n, _, _ in ca.AZURE_ROOTS} == {"DigiCert Global Root CA", "DigiCert Global Root G2", "Microsoft RSA Root Certificate Authority 2017"}
    assert len({t for _, _, t in ca.AZURE_ROOTS}) == 3


# K-24gb: Google Cloud's instance CA, read through the Cloud SQL Admin API with the run's access token.

TOKEN = "ya29." + "a" * 40
INSTANCE = "ledger-gcp-cell"


def gcp_cells(tmp_path, instance=INSTANCE):
    path = tmp_path / "cells.json"
    path.write_text(json.dumps({"cells": {"value": {"gcp": {"kind": "managed", "host": "x.sql.goog", "database_resource_id": instance}}}}))
    return str(path)


def token_file(tmp_path, text=TOKEN + "\n"):
    path = tmp_path / "gcp-token"
    path.write_text(text)
    return str(path)


def test_a_managed_google_cloud_cell_gets_its_instances_own_server_ca(tmp_path, monkeypatch, capsys):
    seen = []

    def reply(url, token=None):
        seen.append((url, token))
        return json.dumps({"serverCaCert": {"cert": GOOD}, "other": "ignored"}).encode()

    monkeypatch.setattr(ca, "fetch_bytes", reply)
    out = tmp_path / "out"
    assert ca.main(["x", gcp_cells(tmp_path), str(out), "my-project-1", token_file(tmp_path)]) == 0
    assert (out / "gcp.pem").read_text() == GOOD
    assert seen == [(f"https://sqladmin.googleapis.com/v1/projects/my-project-1/instances/{INSTANCE}", TOKEN)]
    printed = capsys.readouterr()
    assert printed.out.strip() == "database CA bundles: 1" and TOKEN not in printed.out + printed.err


def test_without_a_project_and_token_google_cloud_is_refused_as_before(tmp_path, monkeypatch):
    monkeypatch.setattr(ca, "fetch_bytes", lambda *a, **k: pytest.fail("fetched"))
    with pytest.raises(SystemExit) as stop:
        ca.main(["x", gcp_cells(tmp_path), str(tmp_path / "out")])
    assert "a managed database in gcp has no public CA bundle this run can fetch yet" in str(stop.value)


@pytest.mark.parametrize("project,instance", [("BAD", INSTANCE), ("my-project-1", "../x"), ("my-project-1", ""), ("my-project-1", None), ("my-project-1/..", INSTANCE)])
def test_a_project_or_instance_that_is_not_a_name_is_refused_and_nothing_is_fetched(tmp_path, monkeypatch, project, instance):
    monkeypatch.setattr(ca, "fetch_bytes", lambda *a, **k: pytest.fail("fetched"))
    path = tmp_path / "cells.json"
    path.write_text(json.dumps({"cells": {"value": {"gcp": {"kind": "managed", "database_resource_id": instance}}}}))
    with pytest.raises(SystemExit):
        ca.main(["x", str(path), str(tmp_path / "out"), project, token_file(tmp_path)])


@pytest.mark.parametrize("text", ["", "short", "has a space in it 1234567890123456", "ya29.x\nsecond line 1234567890123456"])
def test_a_file_that_is_not_an_access_token_is_refused_and_quoted_nowhere(tmp_path, monkeypatch, text):
    monkeypatch.setattr(ca, "fetch_bytes", lambda *a, **k: pytest.fail("fetched"))
    with pytest.raises(SystemExit) as stop:
        ca.main(["x", gcp_cells(tmp_path), str(tmp_path / "out"), "my-project-1", token_file(tmp_path, text)])
    assert text.strip() == "" or text.strip() not in str(stop.value)


@pytest.mark.parametrize("body", [b"", b"[]", b"{}", b'{"serverCaCert": {}}', b'{"serverCaCert": {"cert": 5}}', b'{"serverCaCert": "x"}'])
def test_a_reply_with_no_certificate_is_refused(tmp_path, monkeypatch, body):
    monkeypatch.setattr(ca, "fetch_bytes", lambda url, token=None: body)
    with pytest.raises(SystemExit) as stop:
        ca.main(["x", gcp_cells(tmp_path), str(tmp_path / "out"), "my-project-1", token_file(tmp_path)])
    assert "no server CA certificate" in str(stop.value)


def test_a_reply_that_holds_something_but_certificates_is_refused_and_writes_nothing(tmp_path, monkeypatch):
    bad = json.dumps({"serverCaCert": {"cert": GOOD + "-----BEGIN PRIVATE KEY-----\nAAAA\n-----END PRIVATE KEY-----\n"}}).encode()
    monkeypatch.setattr(ca, "fetch_bytes", lambda url, token=None: bad)
    out = tmp_path / "out"
    with pytest.raises(SystemExit) as stop:
        ca.main(["x", gcp_cells(tmp_path), str(out), "my-project-1", token_file(tmp_path)])
    assert "PRIVATE" not in str(stop.value)
    assert not out.exists()


def test_the_token_goes_in_the_header_only_and_only_over_https():
    src = (ROOT / "scripts" / "fetch_database_ca.py").read_text()
    assert 'headers={"Authorization": f"Bearer {token}"}' in src
    assert ca.SQLADMIN.startswith("https://sqladmin.googleapis.com/")
    with pytest.raises(SystemExit):
        ca.fetch_bytes("http://sqladmin.googleapis.com/x", TOKEN)


def test_the_workflow_keeps_the_token_in_a_private_file_and_removes_it_at_the_end():
    wf = (ROOT / ".github" / "workflows" / "rotate-credentials.yml").read_text()
    assert '(umask 077; gcloud auth print-access-token > "$RUNNER_TEMP/gcp-token")' in wf
    assert 'rm -rf "$RUNNER_TEMP/manifest.json" "$RUNNER_TEMP/pki" "$RUNNER_TEMP/db-ca" "$RUNNER_TEMP/gcp-token"' in wf
    assert "GCP_PROJECT: ${{ steps.gcp.outputs.project_id }}" in wf
    assert "echo \"$GCP_PROJECT\"" not in wf and "cat \"$RUNNER_TEMP/gcp-token\"" not in wf
