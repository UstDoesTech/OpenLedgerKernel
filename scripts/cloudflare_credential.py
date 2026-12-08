#!/usr/bin/env python3
"""Run a command with the Cloudflare API token in its environment, if its layer needs one (I-04).

Only the layer named public-name gets the token. Every other layer runs the command with nothing added,
so the token is never in the environment of a process that does not need it. The value arrives as
CF_API_TOKEN from the step's secret and reaches the command as CLOUDFLARE_API_TOKEN, which the provider
reads. If the secret is not set the layer gets nothing, and the layer makes nothing without a name. The
command replaces this process, so nothing is written to a file or printed. GitHub masks the value in the log
because it is a secret.

Usage: cloudflare_credential.py <layer> -- <command> [argument...]
"""
import os
import re
import sys

LAYER = "public-name"


def environment(layer, env):
    """The variables to add for this layer, or None for an error. An empty dict means none."""
    if layer != LAYER:
        return {}
    token = env.get("CF_API_TOKEN", "")
    if not token:
        return {}
    if re.search(r"[\s\x00-\x1f]", token):
        return None
    return {"CLOUDFLARE_API_TOKEN": token}


def main(argv):
    if len(argv) < 4 or argv[2] != "--":
        print("usage: cloudflare_credential.py <layer> -- <command> [argument...]", file=sys.stderr)
        return 2
    added = environment(argv[1], os.environ)
    if added is None:
        print("::error::the Cloudflare token has a space or a line break in it")
        return 1
    # No command, and no other layer, sees the token under the name the workflow holds it by.
    child = {k: v for k, v in os.environ.items() if k != "CF_API_TOKEN"}
    child.update(added)
    os.execvpe(argv[3], argv[3:], child)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
