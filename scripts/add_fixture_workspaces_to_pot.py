"""Add to an app's POT the strings of its Workspace fixtures, which `bench generate-pot-file` never sees.

Why
    An app that ships its workspaces as fixtures (`<app>/fixtures/workspace.json`, a list of Workspace documents:
    thirteen for neoconstruction) gets none of their strings in its POT. Frappe maps its workspace extractor
    (frappe/gettext/extractors/workspace.py) to `**/workspace/*/*.json` only, one Workspace per file as a module
    exports it, and the extractor returns nothing for a list. So the workspace names, the shortcut labels and the
    header and paragraph texts of the fixture reached no POT, while the desk draws them through `_()`: neither the
    nightly translator nor a session's `fill_po_in_place.py todo` ever saw them, and a label added to the fixture
    stayed in English (neoffice-maintenance#3238).

Who runs it
    - The nightly translation (.github/workflows/translate-po.yml), for every app that has a Workspace fixture,
      between `bench generate-pot-file` and `bench update-po-files`, with no msgid named: every string of the
      fixture reaches the PO, and the robot translates it like any other. A fixture string that must stay as it is
      (a workspace name that is the workspace's address, a word that reads the same in French) is declared in the
      app's `locale/keep_empty.txt`, which the robot reads.
    - A session (neoffice-devops skill `translate`, step 2), on its copy of the POT, between
      `bench generate-pot-file` and `fill_po_in_place.py todo`. This file is the one copy: a session fetches it
      from here (raw.githubusercontent.com/bvisible/neoffice-ci/main/scripts/add_fixture_workspaces_to_pot.py).

How to call it (from the bench directory, with the bench's Python: it imports frappe's extractor and Babel 2.18)
    env/bin/python add_fixture_workspaces_to_pot.py <app> <in.pot> <out.pot> [msgid ...]

    <in.pot> and <out.pot> may be the same file. Without msgids, every string of the fixture the POT lacks is
    added; with msgids, only those. Then give `todo` AND `fill` this same POT: `fill` takes the comment and the
    location of an appended entry from it.

What it guarantees
    - Each fixture item goes through Frappe's own extractor, so an added entry is the one Frappe writes for a
      workspace JSON file: same msgid, same comment (« Label of a shortcut in the … Workspace »). Its location is
      the fixture file at the line of its `"label"` (line 1 for a string that is no label: a header or paragraph).
    - A string the POT already has (same msgid, no context) is left as it is, and a string the fixture repeats is
      added once, at its first place. Nothing else moves: the added entries are written by Babel with the writer
      options of Frappe's `generate_pot` and appended to the text of <in.pot>, which stays byte for byte (a Babel
      read-and-rewrite of the whole POT is not lossless: it drops a wrapped comment line an entry repeats, two in
      neoconstruction's POT on 21.11). The result is read back before it is written; unless it holds every entry
      of <in.pot> unchanged plus the added ones, nothing is written (exit 1).
    - A named msgid that is not in the fixture stops the run before anything is written (exit 1): a typo, or a
      label renamed since.
    - Only <out.pot> is written. The app's tree, its PO and its tracked files are not touched.
    - The hook `ignore_translatable_strings_from` is not applied (no app with workspace fixtures sets it on
      01.12.2026).

Usage: add_fixture_workspaces_to_pot.py <app> <in.pot> <out.pot> [msgid ...]
"""

import io
import json
import sys
from pathlib import Path

from babel.messages.catalog import Catalog
from babel.messages.pofile import read_po, write_po
from frappe.gettext.extractors.workspace import extract


def fixture_path(app):
    """The app's Workspace fixtures, from the bench directory."""
    return Path("apps") / app / app / "fixtures" / "workspace.json"


def fixture_strings(text):
    """(msgid, comments) of every string Frappe's workspace extractor yields, one fixture item at a time."""
    for item in json.loads(text):
        for _lineno, _func, msgid, comments in extract(io.BytesIO(json.dumps(item).encode())):
            yield msgid, comments


def label_line(lines, msgid):
    """The line of the fixture that holds this label, 1 when no line does."""
    needle = '"label": ' + json.dumps(msgid, ensure_ascii=False)
    return next((n for n, line in enumerate(lines, 1) if needle in line), 1)


def entries(catalog):
    """What a catalogue says of each message, to compare two reads of a POT."""
    return {
        (m.id, m.context): (m.locations, m.auto_comments, m.user_comments, sorted(m.flags), m.string)
        for m in catalog
        if m.id
    }


def add_fixture_strings(app, pot_in, pot_out, only=()):
    """Add the fixture's strings the POT lacks (only the named ones when `only` is given); return them."""
    only = set(only)
    fixture = fixture_path(app)
    if not fixture.exists():
        sys.exit(f"{fixture} not found: run from the bench directory, for an app that has Workspace fixtures")
    text = fixture.read_text()
    lines = text.splitlines()
    location = f"{app}/fixtures/workspace.json"

    pot = Path(pot_in).read_bytes()
    catalog = read_po(io.BytesIO(pot))
    before = entries(catalog)

    appended = Catalog()
    added, seen = [], set()
    for msgid, comments in fixture_strings(text):
        seen.add(msgid)
        known = catalog.get(msgid) is not None or appended.get(msgid) is not None
        if not msgid or known or (only and msgid not in only):
            continue
        appended.add(msgid, locations=[(location, label_line(lines, msgid))], auto_comments=comments)
        added.append(msgid)

    missing = only - seen
    if missing:
        sys.exit(f"not in the fixture: {sorted(missing)}")

    result = pot
    if added:
        block = io.BytesIO()
        write_po(block, appended, omit_header=True, sort_output=True, ignore_obsolete=True, width=None)
        result = pot.rstrip(b"\n") + b"\n\n" + block.getvalue().strip(b"\n") + b"\n"
    after = entries(read_po(io.BytesIO(result)))
    changed = [key for key, value in before.items() if after.get(key) != value]
    unexpected = sorted(set(after) - set(before) - {(msgid, None) for msgid in added})
    if changed or unexpected or len(after) != len(before) + len(added):
        sys.exit(f"NOT WRITTEN: entries changed {len(changed)}, unexpected {len(unexpected)}")
    Path(pot_out).write_bytes(result)
    return added


def main(argv):
    if len(argv) < 3:
        sys.exit(__doc__)
    app, pot_in, pot_out = argv[:3]
    added = add_fixture_strings(app, pot_in, pot_out, argv[3:])
    print(f"added {len(added)}:")
    for msgid in added:
        print("  ", repr(msgid))


if __name__ == "__main__":
    main(sys.argv[1:])
