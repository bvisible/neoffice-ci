#!/usr/bin/env python3
"""One DocType, one app: a type defined by two apps of a bench is refused.

    check_one_app_per_type.py <folder of the apps> --app <app under test>

Frappe reads the definitions app after app, in the order they were installed, and writes each one it finds changed: with two,
the last one read wins, and a migrate can turn the type over to the other app without a word. When a type changes hands (the
Website Item left webshop for commera on 24.12.2026) its former definition has to go the same day, and must not come back with
a merge of the former branch.

Only the types of the app under test are judged: a pair of two other apps is theirs to settle, and is not said here. A pair
that is known and wanted goes in KNOWN with its reason.

Exit code: 0 each type has one app; 1 one has two; 2 the folder could not be judged.
"""

import argparse
import json
import os
import sys
from pathlib import Path

# (type, the two apps in alphabetical order): why both may carry it
KNOWN = {
    ("Contract", "erpnext", "erpnextswiss"): "there before this check (24.12.2026)",
    ("POS Settings", "erpnext", "pos_next"): "there before this check (24.12.2026)",
    ("Print Heading", "erpnext", "frappe"): "there before this check (24.12.2026), in Frappe 15 only",
    ("Push Notification Settings", "frappe", "neoffice_theme"): "there before this check (24.12.2026)",
    ("Sales Invoice Reference", "erpnext", "pos_next"): "there before this check (24.12.2026)",
}
# No definition is in there, and a front end holds a hundred thousand files
PASSED_OVER = {".git", "node_modules", "public"}


def read_types(app: Path) -> dict[str, Path]:
    """{type: the file that defines it}, for one app."""
    found = {}
    for folder, below, files in os.walk(app):
        below[:] = [name for name in below if name not in PASSED_OVER]
        path = Path(folder)
        if path.parent.name != "doctype" or f"{path.name}.json" not in files:
            continue
        path /= f"{path.name}.json"
        try:
            said = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(said, dict) and said.get("doctype") == "DocType" and said.get("name"):
            found[said["name"]] = path
    return found


def find_shared(apps: Path, asked: str) -> list[tuple[str, str, Path, Path]]:
    ours = read_types(apps / asked)
    shared = []
    for other in sorted(folder for folder in apps.iterdir() if folder.is_dir() and folder.name != asked):
        theirs = read_types(other)
        shared += [
            (name, other.name, ours[name], theirs[name])
            for name in sorted(set(ours) & set(theirs))
            if (name, *sorted((asked, other.name))) not in KNOWN
        ]
    return shared


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("apps", type=Path)
    parser.add_argument("--app", required=True)
    args = parser.parse_args(argv)
    if not (args.apps / args.app).is_dir():
        print(f"::error::{args.apps / args.app} is not there: nothing could be judged")
        return 2
    shared = find_shared(args.apps, args.app)
    for name, other, ours, theirs in shared:
        print(f"::error::the type « {name} » is defined by {args.app} and by {other}: one of the two has to go")
        print(f"  {ours.relative_to(args.apps)}\n  {theirs.relative_to(args.apps)}")
    if not shared:
        print(f"each type of {args.app} has one app")
    return 1 if shared else 0


if __name__ == "__main__":
    sys.exit(main())
