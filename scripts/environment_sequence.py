#!/usr/bin/env python3
"""Print the order in which the Up workflow works through an environment, and nothing else.

Reads infra/envs/<env>/lifecycle.json (I-04a) and infra/images.json. It prints only layer names,
step ids and image names, which are fixed words in this repository, never an identifier of the
estate. A problem is reported as one short line naming the thing that is wrong.

Usage:
  environment_sequence.py <env>             one line per item: "layer <name>" or "step <id> <by> [<arg>]"
  environment_sequence.py --summary <env>   the same as a Markdown list, for the job summary
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")


def load(env: str) -> tuple[dict, dict]:
    if not NAME.fullmatch(env):
        raise ValueError("the environment name is not valid")
    directory = ROOT / "infra" / "envs" / env
    life = json.loads((directory / "lifecycle.json").read_text())
    images = json.loads((ROOT / "infra" / "images.json").read_text())
    for layer in life["layers"]:
        if not NAME.fullmatch(layer) or not (directory / layer).is_dir():
            raise ValueError(f"layer {layer} is not a layer of this environment")
    return life, images


def sequence(life: dict, images: dict) -> list[tuple]:
    """Each layer, then the steps that sit after it, in the file's order."""
    out = []
    for layer in life["layers"]:
        out.append(("layer", layer))
        for step in life["steps"]:
            if step["after"] != layer:
                continue
            if step["by"] == "workflow":
                image = step["inputs"]["image"]
                if not DIGEST.fullmatch(images.get(image, {}).get("digest", "")):
                    raise ValueError(f"image {image} has no digest in infra/images.json on main. Merge the pull request that adds it")
                out.append(("step", step["id"], "workflow", image))
            else:
                out.append(("step", step["id"], step["by"]))
    return out


def main(argv: list) -> int:
    args = argv[1:]
    summary = args[:1] == ["--summary"]
    if summary:
        args = args[1:]
    if len(args) != 1:
        print("usage: environment_sequence.py [--summary] <env>", file=sys.stderr)
        return 2
    try:
        life, images = load(args[0])
        items = sequence(life, images)
    except Exception as why:  # a short, fixed kind of message, never the file's contents
        text = str(why) if isinstance(why, ValueError) else "could not read the lifecycle file"
        print(f"::error::{text}")
        return 1
    if not summary:
        for item in items:
            print(" ".join(item))
        return 0
    print(f"Disposable: {'yes' if life['disposable'] else 'no'}.\n")
    print("Up works through these in order, and stops at the first failure, at any plan that destroys or replaces something, and at an image that is not yet published:\n")
    for n, item in enumerate(items, 1):
        if item[0] == "layer":
            print(f"{n}. layer `{item[1]}`")
        elif item[2] == "workflow":
            print(f"{n}. image `{item[3]}` must be published (workflow `publish-images`)")
        elif item[2] == "person":
            print(f"{n}. a person's step, `{item[1]}`, done once for the account")
        else:
            print(f"{n}. `{item[1]}` happens on the machine's first boot")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
