#!/usr/bin/env python3
"""Run a command with the Databricks account-level credential in its environment, if its layer needs one (S-08).

Only a layer named workspace-, lakebase- or lakebase-access- followed by aws or azure gets a credential, and
only the credential of that cloud. Every other layer runs the command with nothing added, so a credential
is never in the environment of a process that does not need it. If none of a cloud's three secrets is set,
the layer gets nothing: it is for a cloud whose cell is not Lakebase, where the layer makes nothing. If some
are set and the host or client id is missing, the script stops. The values arrive as environment variables from the step's secrets (DBX_<CLOUD>_HOST,
DBX_<CLOUD>_CLIENT_ID and DBX_<CLOUD>_OAUTH_SECRET) and reach the command as DATABRICKS_* variables.
The command replaces this process, so nothing is written to a file or printed. GitHub masks the
values in the log because they are secrets.

With a client secret the provider signs in with it. Without one, it signs in by workload identity
federation, with the run's own GitHub token, which needs no secret at all.

Usage: databricks_credential.py <layer> -- <command> [argument...]
"""
import os
import re
import sys

LAYER = re.compile(r"^(?:workspace|lakebase|lakebase-access)-(aws|azure)$")


def fail(message):
    print(f"::error::{message}")
    return 1


def environment(layer, env):
    """The variables to add for this layer, or None for an error. An empty dict means none."""
    match = LAYER.match(layer)
    if not match:
        return {}
    cloud = match.group(1).upper()
    host, client, secret = (env.get(f"DBX_{cloud}_{n}", "") for n in ("HOST", "CLIENT_ID", "OAUTH_SECRET"))
    if not host and not client and not secret:
        return {}
    if not host or not client:
        return None
    values = {"DATABRICKS_HOST": host, "DATABRICKS_CLIENT_ID": client}
    values.update({"DATABRICKS_CLIENT_SECRET": secret} if secret else {"DATABRICKS_AUTH_TYPE": "github-oidc"})
    if any(re.search(r"[\r\n]", v) for v in values.values()) or not host.startswith("https://"):
        return None
    return values


def main(argv):
    if len(argv) < 4 or argv[2] != "--":
        print("usage: databricks_credential.py <layer> -- <command> [argument...]", file=sys.stderr)
        return 2
    added = environment(argv[1], os.environ)
    if added is None:
        return fail("this layer needs its Databricks host and client id secrets, the host starting https://, and no value with a line break")
    # No other layer, and no command, sees the credentials of a cloud this layer does not use.
    child = {k: v for k, v in os.environ.items() if not k.startswith("DBX_")}
    child.update(added)
    os.execvpe(argv[3], argv[3:], child)


if __name__ == "__main__":
    sys.exit(main(sys.argv))
