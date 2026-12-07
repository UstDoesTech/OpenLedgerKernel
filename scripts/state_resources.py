#!/usr/bin/env python3
"""Say whether a layer's state still holds anything OpenTofu manages, and print only a count.

Reads the JSON that `tofu show -json` writes for the current state. That JSON holds raw values, so this
prints one line with one whole number. Exit 0 if there is at least one managed resource, 10 if there are
none (data sources do not count), 1 if the file cannot be read, with a fixed message.
"""
import json
import sys
from pathlib import Path


def managed(module: dict) -> int:
    n = sum(1 for r in module.get("resources", []) if r.get("mode") == "managed")
    return n + sum(managed(child) for child in module.get("child_modules", []))


def main(argv: list) -> int:
    if len(argv) != 2:
        print("usage: state_resources.py <state.json>", file=sys.stderr)
        return 2
    try:
        state = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
        n = managed((state.get("values") or {}).get("root_module") or {})
    except Exception:  # never echo the contents or the exception text
        print("::error::could not count the state's resources")
        return 1
    print(f"State: {n} managed resources.")
    return 0 if n else 10


if __name__ == "__main__":
    sys.exit(main(sys.argv))
