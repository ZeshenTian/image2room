#!/usr/bin/env python3
"""Check the asset register. A matching digest is not a redistribution grant."""
import argparse
import hashlib
import json
from pathlib import Path


def inventory(root: Path) -> set[str]:
    entries = set()
    for folder in ("apps/studio/public", "docs/media", "examples"):
        for path in (root / folder).rglob("*"):
            if path.is_file() and path.suffix.lower() not in {".txt", ".md"}:
                entries.add(path.relative_to(root).as_posix())
    entries.add("examples/first-room/proposals.json")
    return entries


def check(root: Path, records: dict) -> tuple[list[str], list[str]]:
    errors = []
    holds = []
    paths = inventory(root)
    for name in sorted(paths.symmetric_difference(records)):
        errors.append(f"Unregistered or missing asset: {name}")
    for name in sorted(paths.intersection(records)):
        row = records[name]
        file = root / name
        if file.is_symlink() or not file.is_file():
            errors.append(f"Missing or linked asset: {name}")
            continue
        if hashlib.sha256(file.read_bytes()).hexdigest() != row.get("sha256"):
            errors.append(f"Digest differs: {name}")
        if not row.get("source") or row.get("status") not in {"documented", "hold"}:
            errors.append(f"Incomplete provenance entry: {name}")
        if row.get("status") == "hold":
            holds.append(name)
    return errors, holds


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--require-clear", action="store_true", help="Fail on outstanding rights checks")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    records = json.loads((root / "docs/asset-inventory.json").read_bytes())
    errors, holds = check(root, records)
    for error in errors:
        print(error)
    print(f"Asset inventory: {len(records)} entries, {len(errors)} errors, {len(holds)} rights holds")
    if holds:
        print("Redistribution blocked. See docs/ASSETS.md")
        if args.require_clear:
            for name in holds:
                print(f"HOLD: {name}")
    return int(bool(errors or (holds and args.require_clear)))


if __name__ == "__main__":
    raise SystemExit(main())
