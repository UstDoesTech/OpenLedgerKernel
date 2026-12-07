#!/usr/bin/env python3
"""Decide what a workflow does with a layer's plan, and print only counts.

Reads the JSON that `tofu show -json <plan>` writes, which holds raw values, so it prints one line
of four whole numbers and sets the exit status. Any other problem exits 1 with a fixed message.

  plan_gate.py <plan.json>             Up. 0 apply it, 10 nothing to do, 20 refuse: it destroys or replaces.
  plan_gate.py --current <plan.json>   Down, before a destroy. 0 the state matches the code (nothing, or only
                                       things to add), 20 refuse: something would change, be replaced or go.
  plan_gate.py --align <plan.json>     Down, a destroy-only environment whose layer does not match its code. 0 the
                                       plan only changes things in place (tags, policies, protections), so it may be
                                       applied first, 20 refuse: it would add, replace or delete something.
  plan_gate.py --skip <plan.json>      Down, a destroy-only environment, after --align refused. 0 the plan adds
                                       something (a thing deleted outside OpenTofu) and replaces and deletes
                                       nothing, so Down leaves the layer as it is and plans the destroy, 20 refuse.
  plan_gate.py --destroy <plan.json>   Down, the destroy plan. 0 destroy it, 10 nothing is left in the
                                       state, 20 refuse: it would add, change or replace something.
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from plan_counts import counts  # noqa: E402


def decide(mode: str, c: dict) -> int:
    if mode == "up":
        if c["destroy"] or c["replace"]:
            return 20
        return 0 if c["add"] or c["change"] else 10
    if mode == "current":
        return 20 if c["change"] or c["replace"] or c["destroy"] else 0
    if mode == "skip":
        return 0 if c["add"] and not (c["replace"] or c["destroy"]) else 20
    if mode == "align":
        return 0 if c["change"] and not (c["add"] or c["replace"] or c["destroy"]) else 20
    if c["add"] or c["change"] or c["replace"]:
        return 20
    return 0 if c["destroy"] else 10


def main(argv: list) -> int:
    args = argv[1:]
    mode = "up"
    if args[:1] in (["--current"], ["--align"], ["--skip"], ["--destroy"]):
        mode, args = args[0][2:], args[1:]
    if len(args) != 1:
        print("usage: plan_gate.py [--current|--align|--skip|--destroy] <plan.json>", file=sys.stderr)
        return 2
    try:
        c = counts(json.loads(Path(args[0]).read_text(encoding="utf-8")))
    except Exception:  # never echo the contents or the exception text
        print("::error::could not count the plan's changes")
        return 1
    print(f"Plan: {c['add']} to add, {c['change']} to change, {c['destroy']} to destroy, {c['replace']} to replace.")
    return decide(mode, c)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
