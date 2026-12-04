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
