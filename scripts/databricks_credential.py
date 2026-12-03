#!/usr/bin/env python3
"""Give the Databricks provider its account-level credential, for the layers that need it (S-08).

Only a layer named workspace-aws or workspace-azure gets one. Every other layer gets nothing, so a
credential is never in the environment of a step that does not need it. The values arrive as
environment variables from one step's secrets (DBX_<CLOUD>_HOST, DBX_<CLOUD>_CLIENT_ID and
DBX_<CLOUD>_OAUTH_SECRET) and leave as DATABRICKS_* lines in the file GITHUB_ENV names.

With a client secret the provider signs in with it. Without one, it signs in by workload identity
federation, with the run's own GitHub token, which needs no secret at all.

It masks every value and prints only the cloud's name or the word none. Never a value.

Usage: databricks_credential.py <layer>
"""
import os
import re
import sys
import uuid

LAYER = re.compile(r"^workspace-(aws|azure)$")


def main(argv):
    if len(argv) != 2:
        print("usage: databricks_credential.py <layer>", file=sys.stderr)
        return 2
    match = LAYER.match(argv[1])
    if not match:
        print("Databricks credential: none")
        return 0
    cloud = match.group(1).upper()
    host = os.environ.get(f"DBX_{cloud}_HOST", "")
    client_id = os.environ.get(f"DBX_{cloud}_CLIENT_ID", "")
    secret = os.environ.get(f"DBX_{cloud}_OAUTH_SECRET", "")
    if not host or not client_id:
        print(f"::error::this layer needs the DATABRICKS_{cloud}_HOST and DATABRICKS_{cloud}_CLIENT_ID secrets on this environment")
        return 1
    values = {"DATABRICKS_HOST": host, "DATABRICKS_CLIENT_ID": client_id}
    if secret:
        values["DATABRICKS_CLIENT_SECRET"] = secret
    else:
        values["DATABRICKS_AUTH_TYPE"] = "github-oidc"
    if any(re.search(r"[\r\n]", v) for v in values.values()):
        print("::error::a Databricks secret holds a line break")
        return 1
    if not host.startswith("https://"):
        print("::error::the Databricks host secret must start with https://")
        return 1
    out = os.environ.get("GITHUB_ENV")
    if not out:
        print("::error::GITHUB_ENV is not set")
        return 1
    with open(out, "a") as handle:
        for name, value in values.items():
            if name != "DATABRICKS_AUTH_TYPE":
                print(f"::add-mask::{value}")
            end = "END_" + uuid.uuid4().hex
            handle.write(f"{name}<<{end}\n{value}\n{end}\n")
    print(f"Databricks credential: {cloud.lower()}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
