#!/usr/bin/env python3
"""Decide what the Up workflow does with a layer's plan, and print only counts.

Reads the JSON that `tofu show -json <plan>` writes, which holds raw values, so it prints one line
of four whole numbers and sets the exit status: 0 apply it, 10 nothing to do, 20 refuse because the
plan destroys or replaces something. Any other problem exits 1 with a fixed message.

Usage: plan_gate.py <plan.json>
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plan_counts import counts  # noqa: E402


def main(argv: list) -> int:
    if len(argv) != 2:
        print("usage: plan_gate.py <plan.json>", file=sys.stderr)
        return 2
    try:
        c = counts(json.loads(Path(argv[1]).read_text(encoding="utf-8")))
    except Exception:  # never echo the contents or the exception text
        print("::error::could not count the plan's changes")
        return 1
    print(f"Plan: {c['add']} to add, {c['change']} to change, {c['destroy']} to destroy, {c['replace']} to replace.")
    if c["destroy"] or c["replace"]:
        return 20
    if c["add"] or c["change"]:
        return 0
    return 10


if __name__ == "__main__":
    sys.exit(main(sys.argv))
