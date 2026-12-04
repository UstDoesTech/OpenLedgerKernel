#!/usr/bin/env python3
"""Fail if any OpenTofu configuration uses a region outside the geo it belongs to.

    python scripts/check_uk_regions.py [PATH ...]      # default: infra/

(The file keeps its first name. It guards every geo, not only the UK.)

Policy lives in one file, infra/geos.json:

    {"enabled": ["uk"], "geos": {"uk": {"aws": [...], "azure": [...], "gcp": [...]}}}

Every region listed for a geo is allowed in that geo. Only enabled geos may be used. Adding a
geo, or enabling one, is a change to that file, reviewed by a person. The guard itself does
not change.

Scans .tf and .tfvars files. Rules:

1. Each environment (infra/envs/<name>/) names its geo in deployment.json, and that geo must
   be enabled. Its files may only use that geo's regions. Files outside envs/ (modules) may
   use the regions of any enabled geo, and take their region from a variable in practice.
2. Any quoted value that looks like an AWS or Google Cloud region (or zone), or is a known
   Azure region, must be an allowed region.
3. Any attribute with the word "region" or "location" in its name and a value that looks like
   a region must be an allowed region. This catches Azure regions the lists miss. A word is
   a run of letters between underscores, hyphens, dots or capitals, so `location`,
   `source_region` and `gatewayLocation` count, and `allocation_method` and `relocation` do
   not.
4. Multi-regions that span countries (Google "EU", "US", "ASIA" and the dual-regions) are
   never allowed.
5. The policy file is checked: names are known, regions are well formed, and no region is in
   two geos.
6. A cell that runs Lakebase needs a region where Lakebase is offered (infra/lakebase_regions.json,
   with the pages it was read from and the date). An environment that sets a cell kind of
   "lakebase" (`cell_kind`, `provider_kind` or an entry of `cell_kinds`) in a .tf or .tfvars
   file is refused if that cloud's region in its geo (the first one the geo lists, which is the
   one modules/regions gives the layers) is not in that file. The file is checked too.

Add `# uk-guard: ignore` to a line to exempt it, with a reason beside it. Values built from
variables (`"${var.x}"`) cannot be checked here, so they should come from modules/regions.
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLOUDS = ("aws", "azure", "gcp")

AWS_RE = re.compile(r"^(af|ap|ca|cn|eu|il|me|mx|sa|us)(-gov|-iso[a-z]?)?-[a-z]+-\d(?P<zone>[a-z])?$")
GCP_RE = re.compile(
    r"^(africa|asia|australia|europe|me|northamerica|southamerica|us)-[a-z]+\d+(?P<zone>-[a-z])?$"
)
# Azure regions the guard knows by name, normalised (lower case, no spaces or hyphens). Not
# exhaustive: rule 3 catches the rest when they are used as a location or region.
AZURE_KNOWN = set(
    """uksouth ukwest
    eastus eastus2 westus westus2 westus3 centralus northcentralus southcentralus westcentralus
    canadacentral canadaeast brazilsouth brazilsoutheast mexicocentral chilecentral
    northeurope westeurope francecentral francesouth germanywestcentral germanynorth
    switzerlandnorth switzerlandwest norwayeast norwaywest swedencentral swedensouth polandcentral
    italynorth spaincentral austriaeast uaenorth uaecentral qatarcentral israelcentral
    southafricanorth southafricawest australiaeast australiasoutheast australiacentral
    australiacentral2 centralindia southindia westindia jioindiawest jioindiacentral japaneast
    japanwest koreacentral koreasouth southeastasia eastasia indonesiacentral malaysiawest
    newzealandnorth chinanorth chinanorth2 chinanorth3 chinaeast chinaeast2 chinaeast3
    usgovvirginia usgovarizona usgovtexas usdodeast usdodcentral""".split()
)
# Google multi-regions and dual-regions span countries; none is confined to one geo.
MULTI_REGIONS = {"eu", "us", "asia", "nam4", "eur4", "eur5", "eur7", "asia1"}

IGNORE = "uk-guard: ignore"
ATTR_RE = re.compile(r"^\s*([A-Za-z0-9_.-]+)\s*=\s*(.*)$")
NAME_WORD = re.compile(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])")
REGION_WORDS = {"region", "regions", "location", "locations"}
STR_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')
REGION_SHAPED = re.compile(r"^[A-Za-z][A-Za-z0-9 -]{2,40}$")
GEO_NAME = re.compile(r"^[a-z][a-z0-9-]{1,30}$")
AZURE_NAME = re.compile(r"^[a-z0-9]{3,40}$")


def names_a_region(attribute: str) -> bool:
    """True if the attribute name has the word region or location in it (rule 3)."""
    return any(w.lower() in REGION_WORDS for w in NAME_WORD.findall(attribute))


def norm(value: str) -> str:
    return re.sub(r"[\s-]", "", value.lower())


@dataclass
class Policy:
    enabled: list[str] = field(default_factory=list)
    geos: dict[str, dict[str, set[str]]] = field(default_factory=dict)
    order: dict[str, dict[str, list[str]]] = field(default_factory=dict)

    def first(self, geo: str, cloud: str) -> str | None:
        """The region a layer uses: the first one the geo lists for the cloud."""
        regions = self.order.get(geo, {}).get(cloud)
        return regions[0] if regions else None

    def allowed(self, geo: str) -> dict[str, set[str]]:
        return {c: set(self.geos[geo].get(c, ())) for c in CLOUDS}

    def allowed_anywhere(self) -> dict[str, set[str]]:
        merged: dict[str, set[str]] = {c: set() for c in CLOUDS}
        for geo in self.enabled:
            for c, regions in self.allowed(geo).items():
                merged[c] |= regions
        return merged


def load_policy(path: Path) -> tuple[Policy, list[str]]:
    """Read and check the policy file. Always returns a usable Policy, plus any errors."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        return Policy(), [f"{path}: cannot read: {e}"]
    errors: list[str] = []
    policy = Policy()
    if not isinstance(data, dict) or set(data) != {"enabled", "geos"}:
        return policy, [f'{path}: must hold exactly "enabled" and "geos"']
    geos, enabled = data["geos"], data["enabled"]
    if not isinstance(geos, dict) or not geos:
        return policy, [f'{path}: "geos" must be an object with at least one geo']
    owner: dict[tuple[str, str], str] = {}
    for geo, clouds in geos.items():
        if not GEO_NAME.match(geo):
            errors.append(f"{path}: bad geo name {geo!r}")
            continue
        if not isinstance(clouds, dict) or set(clouds) != set(CLOUDS):
            errors.append(f"{path}: geo {geo!r} must list exactly {', '.join(CLOUDS)}")
            continue
        policy.geos[geo] = {}
        for cloud in CLOUDS:
            regions = clouds[cloud]
            if not isinstance(regions, list) or not regions or not all(isinstance(r, str) for r in regions):
                errors.append(f"{path}: {geo}.{cloud} must be a non-empty list of region names")
                continue
            ok = set()
            for r in regions:
                if not _well_formed(cloud, r):
                    errors.append(f"{path}: {geo}.{cloud}: {r!r} is not a region name for {cloud}")
                elif (cloud, norm(r)) in owner and owner[(cloud, norm(r))] != geo:
                    errors.append(f"{path}: {cloud} region {r!r} is in both {owner[(cloud, norm(r))]!r} and {geo!r}")
                else:
                    owner[(cloud, norm(r))] = geo
                    ok.add(r)
            policy.geos[geo][cloud] = ok
            policy.order.setdefault(geo, {})[cloud] = [r for r in regions if r in ok]
    if not isinstance(enabled, list) or not enabled or not all(isinstance(g, str) for g in enabled):
        errors.append(f'{path}: "enabled" must be a non-empty list of geo names')
    else:
        for g in enabled:
            if g not in policy.geos:
                errors.append(f"{path}: enabled geo {g!r} is not defined in geos")
        policy.enabled = [g for g in enabled if g in policy.geos]
    return policy, errors


def _well_formed(cloud: str, region: str) -> bool:
    if cloud == "aws":
        m = AWS_RE.match(region)
        return bool(m) and not m.group("zone")
    if cloud == "gcp":
        m = GCP_RE.match(region)
        return bool(m) and not m.group("zone")
    return bool(AZURE_NAME.match(norm(region)))


def strip_comments(text: str) -> list[str]:
    """Return the lines with comments blanked, keeping line numbers. Handles #, // and
    /* */, and leaves anything inside a quoted string alone."""
    out: list[str] = []
    in_block = False
    for raw in text.splitlines():
        line, i, buf, in_str = raw, 0, [], False
        while i < len(line):
            c = line[i]
            if in_block:
                if line.startswith("*/", i):
                    in_block, i = False, i + 2
                else:
                    i += 1
                continue
            if in_str:
                buf.append(c)
                if c == "\\" and i + 1 < len(line):
                    buf.append(line[i + 1])
                    i += 2
                    continue
                if c == '"':
                    in_str = False
                i += 1
                continue
            if c == '"':
                in_str = True
            elif c == "#" or line.startswith("//", i):
                break
            elif line.startswith("/*", i):
                in_block, i = True, i + 2
                continue
            buf.append(c)
            i += 1
        out.append("".join(buf))
    return out


def region_problem(value: str, allowed: dict[str, set[str]], context: str, label: str = "an enabled geo") -> str | None:
    """Return why `value` is not an allowed region, or None if it is fine or not a region."""
    if "${" in value or "%{" in value:
        return None  # built from something else; cannot be checked here
    everything = set().union(*allowed.values())
    allowed_norm = {norm(r) for r in everything}
    n = norm(value)
    if n == "global":
        return None  # a global resource has no region of its own
    zone_of = None
    m = AWS_RE.match(value)
    if m:
        zone_of = value[:-1] if m.group("zone") else value
        looks_like = True
    else:
        g = GCP_RE.match(value)
        looks_like = bool(g)
        if g:
            zone_of = value[: -len(g.group("zone"))] if g.group("zone") else value
    if looks_like:
        return None if zone_of in everything else f"{value!r} is not an allowed region for {label}"
    if n in AZURE_KNOWN and n not in allowed_norm:
        return f"{value!r} is an Azure region outside {label}"
    if context == "attribute" and n in MULTI_REGIONS:
        return f"{value!r} is a multi-region that spans countries and geos"
    if context == "attribute" and REGION_SHAPED.match(value) and n not in allowed_norm:
        return f"{value!r} is not an allowed region for {label}"
    return None


def scan_text(text: str, allowed: dict[str, set[str]], label: str = "an enabled geo") -> list[tuple[int, str]]:
    problems: list[tuple[int, str]] = []
    raw_lines = text.splitlines()
    for no, line in enumerate(strip_comments(text), start=1):
        if IGNORE in raw_lines[no - 1]:
            continue
        seen: set[str] = set()
        m = ATTR_RE.match(line)
        if m and names_a_region(m.group(1)):
            for s in STR_RE.findall(m.group(2)):
                why = region_problem(s, allowed, "attribute", label)
                if why:
                    problems.append((no, f"{m.group(1)} = {why}"))
                    seen.add(s)
        for s in STR_RE.findall(line):
            if s in seen:
                continue
            why = region_problem(s, allowed, "literal", label)
            if why:
                problems.append((no, why))
    return problems


def environment_of(rel: tuple[str, ...]) -> tuple[str | None, bool]:
    """For a path relative to the scanned root: (environment name, loose) where `loose` means
    the file sits directly in envs/ and so belongs to no environment."""
    if "envs" not in rel:
        return None, False
    rest = rel[rel.index("envs") + 1 :]
    if len(rest) >= 2:
        return rest[0], False
    return None, True


def read_deployment(env_dir: Path, policy: Policy) -> tuple[str | None, list[str]]:
    f = env_dir / "deployment.json"
    try:
        data = json.loads(f.read_text())
    except OSError:
        return None, [f'{env_dir}: add deployment.json naming its geo, for example {{"geo": "uk"}}']
    except ValueError as e:
        return None, [f"{f}: not valid JSON: {e}"]
    if not isinstance(data, dict) or set(data) != {"geo"} or not isinstance(data["geo"], str):
        return None, [f'{f}: must be exactly {{"geo": "<name>"}}']
    geo = data["geo"]
    if geo not in policy.geos:
        return None, [f"{f}: geo {geo!r} is not defined in geos.json"]
    if geo not in policy.enabled:
        return None, [f"{f}: geo {geo!r} is not enabled in geos.json"]
    return geo, []


LAKEBASE_FILE = "lakebase_regions.json"
KIND_ALL = re.compile(r'\bcell_kind\s*=\s*"lakebase"')
KIND_PROVIDER = re.compile(r'\bprovider_kind\s*=\s*"lakebase"')
CLOUD_LITERAL = re.compile(r'\bcloud\s*=\s*"(aws|azure|gcp)"')
KIND_MAP = re.compile(r"\bcell_kinds\s*=\s*\{([^}]*)\}")
KIND_ENTRY = re.compile(r'\b(aws|azure|gcp)\s*=\s*"lakebase"')


def load_lakebase(path: Path) -> tuple[dict[str, set[str]], list[str]]:
    """The regions where Lakebase is offered, per cloud, and any problems with the file."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as e:
        return {}, [f"{path}: cannot read: {e}"]
    errors: list[str] = []
    if not isinstance(data, dict) or not {"read_on", "pages", "regions"} <= set(data):
        return {}, [f'{path}: must hold "read_on", "pages" and "regions"']
    if not isinstance(data["read_on"], str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", data["read_on"]):
        errors.append(f'{path}: "read_on" must be a date, YYYY-MM-DD')
    pages = data["pages"]
    if not isinstance(pages, list) or not pages or not all(isinstance(p, str) and p.startswith("https://") for p in pages):
        errors.append(f'{path}: "pages" must list the https pages the regions were read from')
    regions = data["regions"]
    if not isinstance(regions, dict) or set(regions) != set(CLOUDS):
        return {}, errors + [f'{path}: "regions" must list exactly {", ".join(CLOUDS)}']
    out: dict[str, set[str]] = {}
    for cloud in CLOUDS:
        names = regions[cloud]
        if not isinstance(names, list) or not names or not all(isinstance(r, str) and _well_formed(cloud, r) for r in names):
            errors.append(f"{path}: {cloud} must be a non-empty list of {cloud} region names")
            out[cloud] = set()
        else:
            out[cloud] = {norm(r) for r in names}
    return out, errors


def lakebase_clouds(text: str) -> set[str]:
    """The clouds whose cell this configuration sets to Lakebase."""
    code = "\n".join(strip_comments(text))
    if KIND_ALL.search(code):
        return set(CLOUDS)
    clouds: set[str] = set()
    if KIND_PROVIDER.search(code):
        # A call that names its one cloud is a Lakebase cell in that cloud only. Anything else is every cloud.
        named = set(CLOUD_LITERAL.findall(code))
        if len(named) == 1:
            clouds |= named
        else:
            return set(CLOUDS)
    for body in KIND_MAP.findall(code):
        clouds |= set(KIND_ENTRY.findall(body))
    return clouds


def lakebase_problem(cloud: str, region: str | None, offered: dict[str, set[str]]) -> str | None:
    if region is None:
        return f"the geo lists no {cloud} region to run a Lakebase cell in"
    if norm(region) not in offered.get(cloud, set()):
        return f"Lakebase is not offered in {cloud} {region}, so a Lakebase cell cannot run there (infra/lakebase_regions.json)"
    return None


def main(argv: list[str]) -> int:
    paths = [Path(a) for a in argv] or [ROOT / "infra"]
    entries: list[tuple[Path, tuple[str, ...], Path]] = []  # file, path relative to its root, root
    for p in paths:
        if p.is_dir():
            entries += [(f, f.relative_to(p).parts, p) for f in sorted(p.rglob("*"))]
        else:
            entries.append((p, (p.name,), p.parent))
    entries = [e for e in entries if e[0].is_file() and ".terraform" not in e[0].parts]

    errors: list[str] = []
    policy_files = [e[0] for e in entries if e[0].name == "geos.json"] or [ROOT / "infra" / "geos.json"]
    policy, policy_errors = load_policy(policy_files[0])
    errors += policy_errors
    for extra in policy_files[1:]:
        errors += load_policy(extra)[1]

    lakebase_files = [e[0] for e in entries if e[0].name == LAKEBASE_FILE] or [ROOT / "infra" / LAKEBASE_FILE]
    offered, lakebase_errors = load_lakebase(lakebase_files[0])
    errors += lakebase_errors

    anywhere = policy.allowed_anywhere()
    env_geo: dict[Path, str | None] = {}
    env_clouds: dict[Path, dict[str, str]] = {}  # environment -> cloud -> the file that sets Lakebase
    scanned = 0
    for f, rel, root in entries:
        env, loose = environment_of(rel)
        is_config = f.suffix in (".tf", ".tfvars")
        env_dir = None
        if env is not None:
            env_dir = root.joinpath(*rel[: rel.index("envs") + 2])
            if env_dir not in env_geo:
                env_geo[env_dir], more = read_deployment(env_dir, policy)
                errors += more
        if f.name.endswith(".tf.json") or f.name.endswith(".tfvars.json"):
            errors.append(f"{f}: JSON configuration is not scanned by the region guard; use .tf")
            continue
        if not is_config:
            continue
        if loose:
            errors.append(f"{f}: configuration directly in envs/ names no geo; put it in envs/<name>/")
            continue
        scanned += 1
        if env_dir is not None:
            geo = env_geo[env_dir]
            if geo is None:
                continue  # reported above
            allowed, label = policy.allowed(geo), f"geo {geo!r}"
        else:
            allowed, label = anywhere, "the enabled geos"
        for no, why in scan_text(f.read_text(), allowed, label):
            errors.append(f"{f}:{no}: {why}")
        if env_dir is not None:
            for cloud in lakebase_clouds(f.read_text()):
                env_clouds.setdefault(env_dir, {}).setdefault(cloud, str(f))

    for env_dir, clouds in sorted(env_clouds.items()):
        geo = env_geo.get(env_dir)
        if geo is None:
            continue
        for cloud, where in sorted(clouds.items()):
            why = lakebase_problem(cloud, policy.first(geo, cloud), offered)
            if why:
                errors.append(f"{where}: {why}; this environment is in geo {geo!r}")

    for e in errors:
        print(e, file=sys.stderr)
    if errors:
        print(f"Region guard: {len(errors)} problem(s)", file=sys.stderr)
        return 1
    print(f"Region guard: {scanned} file(s) checked, enabled geos: {', '.join(policy.enabled)}; every region is inside its geo")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
