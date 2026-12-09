"""I-01vf: a Lakebase cell is refused in a region where Lakebase is not offered."""
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
INFRA = ROOT / "infra"
SCRIPT = ROOT / "scripts" / "check_uk_regions.py"
GEOS = json.loads((INFRA / "geos.json").read_text())
LAKEBASE = json.loads((INFRA / "lakebase_regions.json").read_text())
FIT = (ROOT / "docs" / "lakebase-fit.md").read_text()

spec = importlib.util.spec_from_file_location("check_uk_regions", SCRIPT)
guard = importlib.util.module_from_spec(spec)
sys.modules["check_uk_regions"] = guard
spec.loader.exec_module(guard)


# ---- the file ------------------------------------------------------------------------------


def test_the_file_names_its_pages_and_the_date_it_was_read():
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", LAKEBASE["read_on"])
    assert LAKEBASE["pages"] and all(p.startswith("https://") for p in LAKEBASE["pages"])
    assert set(LAKEBASE["regions"]) == {"aws", "azure", "gcp"}


def test_the_real_file_passes_the_guards_own_check():
    offered, errors = guard.load_lakebase(INFRA / "lakebase_regions.json")
    assert errors == []
    assert offered["aws"] >= {guard.norm("eu-west-2")} and offered["azure"] >= {guard.norm("uksouth")}


def fit_rows():
    """The region table in docs/lakebase-fit.md: (cloud, region, offered)."""
    rows = []
    for line in FIT.splitlines():
        m = re.match(r"\|\s*(?:UK|Europe)\s*\|\s*(AWS|Azure|Google Cloud)\s+(\S+)\s*\|\s*(Yes|No)\b", line)
        if m:
            cloud = {"AWS": "aws", "Azure": "azure", "Google Cloud": "gcp"}[m.group(1)]
            rows.append((cloud, m.group(2), m.group(3) == "Yes"))
    return rows


def test_every_region_in_geos_json_is_in_the_fit_document_table():
    listed = {(c, r) for geo in GEOS["geos"].values() for c in ("aws", "azure", "gcp") for r in geo[c]}
    in_table = {(c, r) for c, r, _ in fit_rows()}
    missing = {(c, r) for c, r in listed if c != "azure" or r in {"uksouth", "northeurope"}} - in_table
    assert missing == set(), "the document says nothing about these regions"


def test_a_region_in_geos_json_that_the_document_says_offers_lakebase_is_in_the_file():
    offered = {c: {r.lower() for r in regions} for c, regions in LAKEBASE["regions"].items()}
    for cloud, region, yes in fit_rows():
        assert (region in offered[cloud]) == yes, f"{cloud} {region}: the document says {'Yes' if yes else 'No'}"


def test_the_file_names_a_region_of_geos_json_only_if_the_document_agrees():
    # The other direction: a region of geos.json named in the file must be a Yes in the document.
    yes = {(c, r) for c, r, y in fit_rows() if y}
    for geo in GEOS["geos"].values():
        for cloud in ("aws", "azure", "gcp"):
            for region in geo[cloud]:
                if region in LAKEBASE["regions"][cloud]:
                    assert (cloud, region) in yes, (cloud, region)


# ---- the guard ----------------------------------------------------------------------------


def tree(tmp_path, geo, files):
    shutil_copy = lambda name: (tmp_path / name).write_text((INFRA / name).read_text())
    shutil_copy("geos.json")
    shutil_copy("lakebase_regions.json")
    env = tmp_path / "envs" / "e"
    env.mkdir(parents=True)
    (env / "deployment.json").write_text(json.dumps({"geo": geo}))
    for name, body in files.items():
        (env / name).write_text(body)
    return tmp_path


def run(tmp_path):
    return subprocess.run([sys.executable, str(SCRIPT), str(tmp_path)], capture_output=True, text=True)


@pytest.mark.parametrize(
    "geo, cloud, region",
    [
        ("europe", "aws", "eu-north-1"),
        ("uk", "gcp", "europe-west2"),
        ("europe", "gcp", "europe-north1"),
    ],
)
def test_a_lakebase_cell_is_refused_where_lakebase_is_not_offered(tmp_path, geo, cloud, region):
    t = tree(tmp_path, geo, {"main.tf": f'cell_kinds = {{ {cloud} = "lakebase" }}\n'})
    r = run(t)
    assert r.returncode == 1, r.stdout + r.stderr
    assert f"Lakebase is not offered in {cloud} {region}" in r.stderr


@pytest.mark.parametrize(
    "geo, cloud",
    [("uk", "azure"), ("europe", "azure"), ("uk", "aws")],
)
def test_a_lakebase_cell_is_accepted_where_lakebase_is_offered(tmp_path, geo, cloud):
    t = tree(tmp_path, geo, {"main.tf": f'cell_kinds = {{ {cloud} = "lakebase" }}\n'})
    r = run(t)
    assert r.returncode == 0, r.stderr


def test_other_kinds_and_other_clouds_in_the_same_map_are_not_refused(tmp_path):
    t = tree(tmp_path, "europe", {"main.tf": 'cell_kinds = {\n  aws   = "managed"\n  azure = "lakebase"\n  gcp   = "self_hosted"\n}\n'})
    assert run(t).returncode == 0


@pytest.mark.parametrize("line", ['cell_kind = "lakebase"', 'provider_kind = "lakebase"'])
def test_a_single_kind_for_every_cloud_is_checked_against_each_cloud(tmp_path, line):
    t = tree(tmp_path, "uk", {"terraform.tfvars": line + "\n"})
    r = run(t)
    assert r.returncode == 1
    assert "Lakebase is not offered in gcp europe-west2" in r.stderr
    assert "aws eu-west-2" not in r.stderr and "azure uksouth" not in r.stderr


def test_a_comment_or_a_description_that_mentions_lakebase_does_not_count(tmp_path):
    body = '# cell_kind = "lakebase"\nvariable "x" {\n  description = "set cell_kind = \\"lakebase\\" later"\n}\n'
    t = tree(tmp_path, "europe", {"main.tf": body})
    assert run(t).returncode == 0


def test_the_region_used_is_the_first_one_the_geo_lists(tmp_path):
    policy, _ = guard.load_policy(INFRA / "geos.json")
    assert policy.first("uk", "azure") == "uksouth", "ukwest is listed second and is not offered, but uksouth is the one used"
    assert policy.first("europe", "aws") == "eu-north-1"
    assert policy.first("uk", "nowhere") is None


def test_a_missing_or_bad_lakebase_file_fails(tmp_path):
    t = tree(tmp_path, "uk", {"main.tf": "x = 1\n"})
    (t / "lakebase_regions.json").write_text('{"read_on": "yesterday", "pages": [], "regions": {"aws": [], "azure": [], "gcp": []}}')
    r = run(t)
    assert r.returncode == 1 and "read_on" in r.stderr
    (t / "lakebase_regions.json").write_text("not json")
    assert run(t).returncode == 1


def test_a_region_in_the_file_must_be_a_real_name_for_its_cloud(tmp_path):
    t = tree(tmp_path, "uk", {"main.tf": "x = 1\n"})
    data = json.loads((t / "lakebase_regions.json").read_text())
    data["regions"]["aws"].append("northeurope")
    (t / "lakebase_regions.json").write_text(json.dumps(data))
    r = run(t)
    assert r.returncode == 1 and "aws" in r.stderr


def test_the_real_infra_tree_passes_and_no_environment_sets_lakebase_in_a_region_without_it():
    r = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize("cloud", ["aws", "azure"])
def test_a_lakebase_call_that_names_its_one_cloud_is_checked_for_that_cloud_only(tmp_path, cloud):
    body = f'module "cell" {{\n  cloud         = "{cloud}"\n  provider_kind = "lakebase"\n}}\n'
    assert run(tree(tmp_path, "uk", {"main.tf": body})).returncode == 0


def test_a_lakebase_call_that_names_gcp_is_still_refused_in_the_uk(tmp_path):
    body = 'module "cell" {\n  cloud         = "gcp"\n  provider_kind = "lakebase"\n}\n'
    r = run(tree(tmp_path, "uk", {"main.tf": body}))
    assert r.returncode == 1 and "Lakebase is not offered in gcp europe-west2" in r.stderr


def test_a_lakebase_call_that_names_two_clouds_is_checked_for_every_cloud(tmp_path):
    body = 'a = { cloud = "aws" }\nb = { cloud = "azure" }\nprovider_kind = "lakebase"\n'
    r = run(tree(tmp_path, "uk", {"main.tf": body}))
    assert r.returncode == 1 and "gcp europe-west2" in r.stderr
