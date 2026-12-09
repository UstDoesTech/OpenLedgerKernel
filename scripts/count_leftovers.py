#!/usr/bin/env python3
"""Count what is left in each cloud after an environment is torn down, and print only counts (I-04e).

Every resource of an environment carries the tag or label ledger_environment=<env>. This reads the
cloud listings that scripts/leftover_listing.sh wrote to a directory, and prints numbers and cloud
names. It never prints a name, an address or an identifier from a listing, even when a file is not
what it expects.

Usage:
  count_leftovers.py count <env> <listing directory>   print the counts, exit 1 if anything is left
  count_leftovers.py regions <env>                     the AWS regions to ask, one per line
  count_leftovers.py kms-arns <listing directory>      the KMS key addresses in the AWS listings, one per line
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
TAG = "ledger_environment"
# Google Cloud never deletes key rings or keys, so these stay for ever and are not a fault.
GCP_KEPT = {"cloudkms.googleapis.com/KeyRing", "cloudkms.googleapis.com/CryptoKey"}
KMS_KEY = re.compile(r"^arn:aws[a-z-]*:kms:[a-z0-9-]+:[0-9]+:key/[0-9a-f-]+$")


def load(path: Path):
    return json.loads(path.read_text())


def aws_arns(directory: Path) -> set[str]:
    found = set()
    for f in sorted(directory.glob("aws-*.json")):
        for item in load(f).get("ResourceTagMappingList", []):
            found.add(item["ResourceARN"])
    return found


def kms_states(directory: Path) -> dict[str, str]:
    states = {}
    f = directory / "aws-kms-states.txt"
    if f.exists():
        for line in f.read_text().splitlines():
            arn, _, state = line.partition(" ")
            states[arn] = state.strip()
    return states


def count(env: str, directory: Path) -> tuple[list[str], int]:
    lines, left = [], 0
    if (directory / "not-checked-aws").exists() or not list(directory.glob("aws-*.json")):
        lines.append("AWS: not checked.")
    else:
        arns = aws_arns(directory)
        states = kms_states(directory)
        waiting = {a for a in arns if KMS_KEY.match(a) and states.get(a) == "PendingDeletion"}
        n = len(arns - waiting)
        left += n
        lines.append(f"AWS: {n} left, {len(waiting)} key(s) waiting to be deleted.")
    f = directory / "azure.json"
    if f.exists():
        n = sum(1 for g in load(f) if (g.get("tags") or {}).get(TAG) == env)
        left += n
        lines.append(f"Azure: {n} resource group(s) left.")
    else:
        lines.append("Azure: not checked.")
    f = directory / "gcp.json"
    if f.exists():
        mine = [r for r in load(f) if (r.get("labels") or {}).get(TAG) == env]
        kept = sum(1 for r in mine if r.get("assetType") in GCP_KEPT)
        n = len(mine) - kept
        left += n
        lines.append(f"Google Cloud: {n} left, {kept} key ring(s) and key(s) that cannot be deleted.")
    else:
        lines.append("Google Cloud: not checked.")
    return lines, left


def regions(env: str) -> list[str]:
    geo = load(ROOT / "infra" / "envs" / env / "deployment.json")["geo"]
    return load(ROOT / "infra" / "geos.json")["geos"][geo]["aws"]


def main(argv: list) -> int:
    try:
        if argv[1] == "count" and len(argv) == 4 and NAME.fullmatch(argv[2]):
            lines, left = count(argv[2], Path(argv[3]))
            print("\n".join(lines))
            print("Nothing is left in what was checked." if left == 0 else f"{left} resource(s) are left.")
            return 0 if left == 0 else 1
        if argv[1] == "regions" and len(argv) == 3 and NAME.fullmatch(argv[2]):
            print("\n".join(regions(argv[2])))
            return 0
        if argv[1] == "kms-arns" and len(argv) == 3:
            print("\n".join(sorted(a for a in aws_arns(Path(argv[2])) if KMS_KEY.match(a))))
            return 0
        print("usage: count_leftovers.py count <env> <dir> | regions <env> | kms-arns <dir>", file=sys.stderr)
        return 2
    except Exception:  # never echo a listing or the exception text
        print("::error::could not count what is left")
        return 3


if __name__ == "__main__":
    sys.exit(main(sys.argv))
