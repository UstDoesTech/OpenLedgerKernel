#!/usr/bin/env python3
"""Builds the two files a Lakebase project's administrator signs in with, for the workflow that carries them
from GitHub into the cell's cloud secret (K-24bs, decision D-29).

It reads the environment's secrets from the process environment, checks their shape, and writes one JSON
object with two entries, admin-oauth.json and admin.conn, to the path it is given, readable by this user
only. That object is the secret's whole value, which is what the API machine's one-off role step reads.

This repository is public, so it prints one line of counts and, on a refusal, the name of the setting that
was wrong and a fixed reason. It never prints a value.

Usage: LAKEBASE_ADMIN_...=<values> lakebase_administrator_files.py <output file>
"""
import json
import os
import re
import sys
from pathlib import Path

UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
WORKSPACE = re.compile(r"^https://[A-Za-z0-9.-]+/?$")
ENDPOINT = re.compile(r"^projects/[a-z][a-z0-9-]{0,62}/branches/[a-z][a-z0-9-]{0,62}/endpoints/[a-z][a-z0-9-]{0,62}$")
WORD = re.compile(r"^[a-z][a-z0-9_]{0,30}$")
AUDIENCE = re.compile(r"^[A-Za-z0-9._:/-]{1,200}$")


def refuse(setting: str, reason: str) -> None:
    print(f"lakebase administrator: {setting} {reason}", file=sys.stderr)
    sys.exit(1)


def read(name: str, required: bool = True) -> str:
    value = os.environ.get(name, "")
    if "\n" in value or "\r" in value:
        refuse(name, "must be one line")
    if value != value.strip():
        refuse(name, "must have no space at either end")
    if required and not value:
        refuse(name, "is not set")
    return value


def build() -> dict:
    workspace = read("LAKEBASE_ADMIN_WORKSPACE")
    if not WORKSPACE.match(workspace):
        refuse("LAKEBASE_ADMIN_WORKSPACE", "must be an https address with no path")
    client_id = read("LAKEBASE_ADMIN_CLIENT_ID")
    if not UUID.match(client_id):
        refuse("LAKEBASE_ADMIN_CLIENT_ID", "must be a lower-case application id")
    endpoint = read("LAKEBASE_ADMIN_ENDPOINT")
    if not ENDPOINT.match(endpoint):
        refuse("LAKEBASE_ADMIN_ENDPOINT", "must be projects/<project>/branches/<branch>/endpoints/<endpoint>")
    oauth = {"workspace": workspace.rstrip("/"), "client_id": client_id, "endpoint": endpoint}

    secret = read("LAKEBASE_ADMIN_CLIENT_SECRET", required=False)
    if secret:
        if re.search(r"\s", secret):
            refuse("LAKEBASE_ADMIN_CLIENT_SECRET", "must hold no space")
        oauth["client_secret"] = secret
    else:
        # No client secret means federation of the machine's own identity, which names the identity and the audience.
        identity = read("LAKEBASE_ADMIN_FEDERATION_IDENTITY", required=False)
        audience = read("LAKEBASE_ADMIN_FEDERATION_AUDIENCE", required=False)
        if not identity or not audience:
            refuse("LAKEBASE_ADMIN_CLIENT_SECRET", "is not set, so the federation identity and audience are needed")
        if not WORD.match(identity):
            refuse("LAKEBASE_ADMIN_FEDERATION_IDENTITY", "must be a lower-case word")
        if not AUDIENCE.match(audience):
            refuse("LAKEBASE_ADMIN_FEDERATION_AUDIENCE", "has a character that is not allowed")
        oauth["identity"] = identity
        oauth["audience"] = audience

    conn = read("LAKEBASE_ADMIN_CONN")
    fields = dict(part.split("=", 1) for part in conn.split() if "=" in part)
    if not fields.get("host") or not fields.get("dbname"):
        refuse("LAKEBASE_ADMIN_CONN", "must name a host and a database")
    if "password" in conn.lower():
        refuse("LAKEBASE_ADMIN_CONN", "must hold no password: the administrator signs in with a token")
    if fields.get("user") != client_id:
        refuse("LAKEBASE_ADMIN_CONN", "must name the administrator's application id as its user")
    return {"admin-oauth.json": json.dumps(oauth), "admin.conn": conn}


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: lakebase_administrator_files.py <output file>", file=sys.stderr)
        return 2
    bundle = build()
    out = Path(argv[1])
    os.umask(0o077)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(json.dumps(bundle))
    print(f"lakebase administrator: entries {len(bundle)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
