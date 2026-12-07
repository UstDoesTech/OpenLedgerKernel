#!/usr/bin/env python3
"""Print the order in which the Up workflow works through an environment, and nothing else.

Reads infra/envs/<env>/lifecycle.json (I-04a) and infra/images.json. It prints only layer names,
step ids and image names, which are fixed words in this repository, never an identifier of the
estate. A problem is reported as one short line naming the thing that is wrong.

Usage:
  environment_sequence.py <env>                  one line per item: "layer <name>" or "step <id> <by> [<arg>]"
  environment_sequence.py --summary <env>        the same as a Markdown list, for the job summary
  environment_sequence.py --down <env>           the layers in reverse, for Down (refused unless disposable)
  environment_sequence.py --down --summary <env> the same as a Markdown list
  environment_sequence.py --destroy-only <env>   "yes" if the environment can only be torn down, otherwise "no"
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = re.compile(r"^[a-z][a-z0-9-]{0,30}$")
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
# The Flatcar images are files, not container images. Each is checked against the sha256 pinned for it.
FLATCAR = {"flatcar": ("aws", "azure", "gcp"), "flatcar-aws": ("aws",), "flatcar-azure": ("azure",), "flatcar-gcp": ("gcp",)}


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
    if life.get("destroy_only") is True:
        raise ValueError("this environment can only be torn down. Its code is a frozen copy, kept to destroy what it made")
    out = []
    for layer in life["layers"]:
        out.append(("layer", layer))
        for step in life["steps"]:
            if step["after"] != layer:
                continue
            if step["by"] == "workflow":
                image = step["inputs"]["image"]
                if image in FLATCAR:
                    files = images.get("flatcar", {}).get("files", {})
                    if not all(SHA256.fullmatch(files.get(cloud, {}).get("sha256", "")) for cloud in FLATCAR[image]):
                        raise ValueError(f"image {image} has no sha256 pinned in infra/images.json on main. Merge the pull request that pins it")
                elif not DIGEST.fullmatch(images.get(image, {}).get("digest", "")):
                    raise ValueError(f"image {image} has no digest in infra/images.json on main. Merge the pull request that adds it")
                out.append(("step", step["id"], "workflow", image))
            else:
                out.append(("step", step["id"], step["by"]))
    return out


def teardown(life: dict) -> list[tuple]:
    """The layers in reverse order. Only a disposable environment with layers may be torn down."""
    if life["disposable"] is not True:
        raise ValueError("the lifecycle file does not mark this environment disposable")
    if not life["layers"]:
        raise ValueError("the lifecycle file lists no layers")
    return [("layer", layer) for layer in reversed(life["layers"])]


def main(argv: list) -> int:
    args = argv[1:]
    summary = "--summary" in args
    down = "--down" in args
    flag = "--destroy-only" in args
    args = [a for a in args if a not in ("--summary", "--down", "--destroy-only")]
    if len(args) != 1:
        print("usage: environment_sequence.py [--down] [--summary] [--destroy-only] <env>", file=sys.stderr)
        return 2
    try:
        life, images = load(args[0])
        if flag:
            print("yes" if life.get("destroy_only") is True else "no")
            return 0
        items = teardown(life) if down else sequence(life, images)
    except Exception as why:  # a short, fixed kind of message, never the file's contents
        text = str(why) if isinstance(why, ValueError) else "could not read the lifecycle file"
        print(f"::error::{text}")
        return 1
    if not summary:
        for item in items:
            print(" ".join(item))
        return 0
    if down:
        print("Down destroys these layers in this order, and stops at the first failure and at any layer whose state no longer matches its code. It needs the environment's name typed as the confirmation, and the approval of the `infra-apply` environment:\n")
        for n, item in enumerate(items, 1):
            print(f"{n}. layer `{item[1]}`")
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
