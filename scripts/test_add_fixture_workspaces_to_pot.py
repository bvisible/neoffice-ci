"""The fixture tool adds the strings of a Workspace fixture to a POT and moves nothing else (21.11), and the nightly
translation runs it between `generate-pot-file` and `update-po-files` (01.12, neoffice-maintenance#3238).

The tool imports frappe's extractor: its tests run with a bench's Python, from this folder, and skip without frappe
(the self tests of this repository have none; the workflow's test still runs there):

    /home/neoffice/frappe-bench/env/bin/python -m unittest test_add_fixture_workspaces_to_pot.py
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

try:
    from babel.messages.catalog import Catalog
    from babel.messages.pofile import read_po, write_po

    import add_fixture_workspaces_to_pot as tool
except ImportError:  # no frappe (or no Babel) here: the tool's own tests skip, the workflow's test runs
    tool = None

WORKFLOW = HERE.parent / ".github" / "workflows" / "translate-po.yml"

FIXTURE = [
    {
        "doctype": "Workspace",
        "name": "Building Site",
        "label": "Building Site",
        "content": json.dumps([{"type": "header", "data": {"text": "Your site"}}]),
        "shortcuts": [{"label": "Submittals", "type": "DocType"}, {"label": "Tendering", "type": "DocType"}],
    },
    {
        "doctype": "Workspace",
        "name": "Chantier Qualité",
        "label": "Chantier Qualité",
        "shortcuts": [{"label": "Submittals", "type": "DocType"}, {"label": "NCR", "type": "DocType"}],
    },
]


@unittest.skipIf(tool is None, "frappe's workspace extractor is not importable here (run it with a bench's Python)")
class TestAddFixtureWorkspaces(unittest.TestCase):
    def setUp(self):
        self.cwd = os.getcwd()
        self.root = Path(tempfile.mkdtemp())
        fixtures = self.root / "apps" / "demo_app" / "demo_app" / "fixtures"
        fixtures.mkdir(parents=True)
        (fixtures / "workspace.json").write_text(json.dumps(FIXTURE, indent=1, ensure_ascii=False))
        catalog = Catalog(project="Demo App")
        catalog.add("Tendering", locations=[("demo_app/hooks.py", 3)], auto_comments=["already here"])
        catalog.add("Save", locations=[("demo_app/api.py", 9)])
        # two comments Babel wraps at 76 columns into the same second line: a read-and-rewrite drops one of them
        catalog.add(
            "The depot",
            locations=[("demo_app/demo_app/doctype/demo_settings/demo_settings.json", 344)],
            auto_comments=[
                f"Option for the '{field}' (Select) field in DocType 'Construction Settings'"
                for field in ("Kilometres of a private car", "Travel time of a private car")
            ],
        )
        out = io.BytesIO()
        write_po(out, catalog, sort_output=True, ignore_obsolete=True, width=None)
        self.pot = self.root / "main.pot"
        self.pot.write_bytes(out.getvalue())
        os.chdir(self.root)

    def tearDown(self):
        os.chdir(self.cwd)
        shutil.rmtree(self.root)

    def read(self, path):
        with open(path, "rb") as f:
            return {m.id: m for m in read_po(f) if m.id}

    def test_adds_what_the_pot_lacks_and_keeps_the_rest(self):
        out = self.root / "out.pot"
        added = tool.add_fixture_strings("demo_app", self.pot, out)
        self.assertEqual(
            sorted(added), sorted(["Building Site", "Your site", "Submittals", "Chantier Qualité", "NCR"])
        )
        pot = self.read(out)
        # added once, at its first place, with the extractor's comment and the fixture line of its label
        self.assertEqual(
            pot["Submittals"].auto_comments, ["Label of a shortcut in the Building Site Workspace"]
        )
        lines = (self.root / "apps/demo_app/demo_app/fixtures/workspace.json").read_text().splitlines()
        self.assertIn('"label": "Submittals"', lines[pot["Submittals"].locations[0][1] - 1])
        self.assertEqual(pot["Your site"].locations, [("demo_app/fixtures/workspace.json", 1)])
        # what the POT had is left as it was
        self.assertEqual(pot["Tendering"].locations, [("demo_app/hooks.py", 3)])
        self.assertEqual(pot["Tendering"].auto_comments, ["already here"])
        self.assertEqual(pot["Save"].locations, [("demo_app/api.py", 9)])

    def test_the_pot_it_was_given_stays_byte_for_byte(self):
        before = self.pot.read_bytes()
        self.assertEqual(before.count(b"#. 'Construction Settings'"), 2)
        out = self.root / "out.pot"
        tool.add_fixture_strings("demo_app", self.pot, out)
        self.assertTrue(out.read_bytes().startswith(before.rstrip(b"\n") + b"\n\n"))

    def test_named_msgids_only(self):
        added = tool.add_fixture_strings("demo_app", self.pot, self.pot, ["Submittals", "NCR"])
        self.assertEqual(sorted(added), ["NCR", "Submittals"])
        self.assertEqual(sorted(self.read(self.pot)), ["NCR", "Save", "Submittals", "Tendering", "The depot"])

    def test_a_named_msgid_outside_the_fixture_writes_nothing(self):
        before = self.pot.read_bytes()
        with self.assertRaises(SystemExit):
            tool.add_fixture_strings("demo_app", self.pot, self.pot, ["Submittals", "Submitals"])
        self.assertEqual(self.pot.read_bytes(), before)

    def test_a_second_run_adds_nothing_and_leaves_the_file_as_it_is(self):
        tool.add_fixture_strings("demo_app", self.pot, self.pot)
        first = self.pot.read_bytes()
        self.assertEqual(tool.add_fixture_strings("demo_app", self.pot, self.pot), [])
        self.assertEqual(self.pot.read_bytes(), first)


class TestTheNightRunsIt(unittest.TestCase):
    """The nightly translation adds the fixture's strings to the POT before the PO files are merged from it."""

    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")

    def test_between_generate_pot_file_and_update_po_files(self):
        generate = self.text.index("bench generate-pot-file --app")
        tool_run = self.text.index('add_fixture_workspaces_to_pot.py" "$APP"')
        update = self.text.index("bench update-po-files --app")
        self.assertLess(generate, tool_run)
        self.assertLess(tool_run, update)

    def test_only_for_an_app_with_a_workspace_fixture_and_from_this_repository(self):
        self.assertIn('/fixtures/workspace.json"', self.text)
        self.assertIn(
            "https://raw.githubusercontent.com/bvisible/neoffice-ci/main/scripts/add_fixture_workspaces_to_pot.py",
            self.text,
        )
        self.assertTrue((HERE / "add_fixture_workspaces_to_pot.py").is_file())


if __name__ == "__main__":
    unittest.main()
