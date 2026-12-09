#!/usr/bin/env python3
"""Writes ui/currencies.js from the kernel's currency list, or checks that it is up to date.

The page needs each currency's minor-unit exponent to show an amount (D-32). The list is the
kernel's own (`crates/ledger-core/data/iso4217.csv`), so the page and the kernel cannot disagree.
A test in `crates/api/src/ui.rs` also compares the file with the list the Rust code loads.

    python3 scripts/gen_ui_currencies.py          write ui/currencies.js
    python3 scripts/gen_ui_currencies.py --check  fail if it is out of date
"""
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "crates/ledger-core/data/iso4217.csv"
TARGET = ROOT / "ui/currencies.js"


def render() -> str:
    rows = [
        line
        for line in SOURCE.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    ]
    entries = []
    for row in csv.DictReader(rows):
        exponent = row["minor_units"].strip()
        entries.append((row["code"].strip(), exponent if exponent.isdigit() else "null"))
    entries.sort()
    body = "".join(f"  {code}: {exponent},\n" for code, exponent in entries)
    return (
        "// Written by scripts/gen_ui_currencies.py from crates/ledger-core/data/iso4217.csv. Do not edit.\n"
        "//\n"
        "// The digits after the decimal point for each currency on the kernel's list. A currency that\n"
        "// has no minor unit, such as gold, is null, and the page shows its amounts in whole minor\n"
        "// units only (D-32).\n"
        "export const EXPONENTS = Object.freeze({\n" + body + "});\n"
    )


def main() -> int:
    text = render()
    if "--check" in sys.argv[1:]:
        if TARGET.read_text(encoding="utf-8") != text:
            print("ui/currencies.js is out of date: run python3 scripts/gen_ui_currencies.py")
            return 1
        print(f"ui/currencies.js is up to date ({text.count(chr(10)) - 7} currencies)")
        return 0
    TARGET.write_text(text, encoding="utf-8")
    print(f"wrote {TARGET.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
