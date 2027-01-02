"""version-15 is carried into version-16: what is settled by rule, what is left to a person, and what is never pushed.

Each case runs in a throwaway clone and its origin.
"""

import contextlib
import io
import json
import os
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

import carry_to_16 as tool

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "carry-to-16.yml"

PO = 'msgid ""\nmsgstr ""\n"Language: fr\\n"\n\nmsgid "Bill"\nmsgstr "{bill}"\n\nmsgid "Total"\nmsgstr "{total}"\n'


def doctype(**more):
    fields = [{"fieldname": "title", "fieldtype": "Data", "label": "Title"}]
    fields += [{"fieldname": name, "fieldtype": kind} for name, kind in more.pop("extra", {}).items()]
    fields[0].update(more.pop("title", {}))
    order = [field["fieldname"] for field in fields]
    return json.dumps({"field_order": order, "fields": fields, "modified": "2026-01-01", "name": "X", **more}, indent=1)


class CarryCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.repo = self.root / "app"
        subprocess.run(["git", "init", "-q", "--bare", str(self.root / "origin")], check=True)
        subprocess.run(["git", "init", "-q", "-b", "version-15", str(self.repo)], check=True)
        self.git("config", "user.email", "test@example.com")
        self.git("config", "user.name", "test")
        self.git("remote", "add", "origin", str(self.root / "origin"))
        self.commit("version-15", "base", {"app/a.py": "one = 1\n\n\n\ntwo = 2\n", "app/x.json": doctype(),
            "app/locale/fr.po": PO.format(bill="Facture", total="Total"), "app/main.pot": "a\n",
            ".github/workflows/ci.yml": "python: 3.12\n", "app/public/build.js": "built 1\n"})
        self.git("branch", "version-16")
        self.commit("version-16", "engine", {"app/engine.py": "major = 16\n", ".github/workflows/ci.yml": "python: 3.14\n",
            "app/main.pot": "a of 16\n", "app/public/build.js": "built of 16\n"})

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True).stdout

    def commit(self, branch, subject, files):
        if self.git("branch", "--list", branch):  # the very first commit makes its branch
            self.git("checkout", "-q", branch)
        for name, text in files.items():
            target = self.repo / name
            if text is None:
                target.unlink()
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", subject)
        self.git("push", "-q", "origin", branch)

    def run_tool(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = tool.main(["--repo", str(self.repo), *map(str, args)])
        return code, out.getvalue()

    def on_16(self, name):
        done = subprocess.run(
            ["git", "-C", str(self.root / "origin"), "show", f"version-16:{name}"], capture_output=True, text=True
        )
        return done.stdout if done.returncode == 0 else None


class TestWhatIsCarried(CarryCase):
    def test_a_fix_reaches_version_16_and_the_next_run_has_nothing_to_do(self):
        self.commit("version-15", "fix: two is three", {"app/a.py": "one = 1\n\n\n\ntwo = 3\n"})
        self.assertEqual(self.run_tool()[0], 0)
        self.assertEqual(self.on_16("app/a.py"), "one = 1\n\n\n\ntwo = 2\n", "nothing is pushed without --push")
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.on_16("app/a.py"), "one = 1\n\n\n\ntwo = 3\n")
        self.assertEqual(self.on_16("app/engine.py"), "major = 16\n")
        self.assertIn("- fix: two is three", self.git("log", "-1", "--format=%B", "origin/version-16"))
        self.assertIn("up to date", self.run_tool("--push")[1])

    def test_the_message_of_the_merge_never_stops_the_tests_of_version_16(self):
        """« [skip ci] » anywhere in the head commit stops every workflow of the push: the robot of the translations writes it."""
        self.commit("version-15", "chore(i18n): auto-translate new strings [skip ci]", {"app/locale/fr.po": PO.format(bill="Note", total="Total")})
        self.commit("version-15", "fix: two is three", {"app/a.py": "one = 1\n\n\n\ntwo = 3\n"})
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        message = self.git("log", "-1", "--format=%B", "origin/version-16")
        self.assertIn("- chore(i18n): auto-translate new strings\n- fix: two is three", message)
        self.assertNotIn("skip ci", message)

    def test_a_branch_with_nothing_of_its_own_is_moved_forward(self):
        self.git("push", "-q", "-f", "origin", "version-15:version-16")
        self.commit("version-15", "fix: two is three", {"app/a.py": "two = 3\n"})
        code, said = self.run_tool("--push")
        self.assertEqual((code, "fast forward" in said), (0, True), said)
        self.assertEqual(self.git("rev-parse", "origin/version-16"), self.git("rev-parse", "origin/version-15"))

    def test_the_workflows_the_template_and_the_built_front_end_of_16_stay(self):
        self.commit("version-15", "ci: another python", {".github/workflows/ci.yml": "python: 3.13\n",
            ".github/workflows/new.yml": "x\n", "app/main.pot": "a of 15\n"})
        self.commit("version-15", "[skip-build] frontend artifacts for 123", {"app/public/build.js": "built 2\n",
            "app/public/chunk.js": "chunk\n"})
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.on_16(".github/workflows/ci.yml"), "python: 3.14\n")
        self.assertIsNone(self.on_16(".github/workflows/new.yml"))
        self.assertEqual(self.on_16("app/main.pot"), "a of 16\n")
        self.assertEqual(self.on_16("app/public/build.js"), "built of 16\n")
        self.assertIsNone(self.on_16("app/public/chunk.js"))

    def test_a_template_that_only_repeats_an_older_one_of_version_15_follows_it(self):
        """Nothing makes the template again on version-16: a copy left there stayed behind the strings that were carried."""
        self.commit("version-16", "no template of its own", {"app/main.pot": "a\n"})
        self.commit("version-15", "feat: a page", {"app/a.py": "one = 1\n\n\n\ntwo = 3\n", "app/main.pot": "a\nb\n"})
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.on_16("app/main.pot"), "a\nb\n")

    def test_a_template_an_earlier_carry_left_behind_is_caught_up_by_the_next_one(self):
        self.commit("version-16", "no template of its own", {"app/main.pot": "a\n"})
        self.commit("version-15", "feat: a page", {"app/main.pot": "a\nb\n"})
        self.git("checkout", "-q", "version-16")
        self.git("merge", "-q", "-s", "ours", "-m", "a carry that kept the old template", "version-15")
        self.git("push", "-q", "origin", "version-16")
        self.commit("version-15", "fix: two is three", {"app/a.py": "one = 1\n\n\n\ntwo = 3\n"})
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.on_16("app/main.pot"), "a\nb\n")

    def test_a_template_with_strings_of_its_own_still_receives_the_ones_version_15_adds(self):
        """Nothing makes the template again on version-16 (commera, 25.12.2026): once a string of version-16 stood in it, every
        new string of version-15 was carried in the code and left out of the template, and the suite of version-16 was red."""
        first = 'msgid "Bill"\nmsgstr ""\n'
        self.commit("version-15", "a template", {"app/main.pot": first})
        self.commit("version-16", "a template", {"app/main.pot": first})
        self.assertEqual(self.run_tool("--push")[0], 0)
        own = first + '\nmsgid "Only in 16"\nmsgstr ""\n'
        self.git("checkout", "-q", "version-16")
        self.git("pull", "-q", "--ff-only", "origin", "version-16")
        self.commit("version-16", "a string of its own", {"app/main.pot": own})
        self.commit("version-15", "feat: a page", {"app/main.pot": '#: app/a.py\nmsgid "New"\nmsgstr ""\n\n' + first})
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.on_16("app/main.pot"), own + '\n#: app/a.py\nmsgid "New"\nmsgstr ""\n')
        # what version-16 took out of its template since does not come back with the next string
        self.git("checkout", "-q", "version-16")
        self.git("pull", "-q", "--ff-only", "origin", "version-16")
        self.commit("version-16", "made again", {"app/main.pot": own})
        self.commit("version-15", "feat: another", {"app/a.py": "one = 1\n\n\n\ntwo = 4\n",
            "app/main.pot": '#: app/a.py\nmsgid "New"\nmsgstr ""\n\n' + first + '\nmsgid "Newer"\nmsgstr ""\n'})
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.on_16("app/main.pot"), own + '\nmsgid "Newer"\nmsgstr ""\n')

    def test_a_first_template_is_carried_and_one_that_version_16_dropped_stays_out(self):
        self.commit("version-16", "no template", {"app/main.pot": None})
        self.commit("version-15", "feat: a page", {"app/main.pot": "a\nb\n", "app/part/main.pot": "c\n"})
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.on_16("app/part/main.pot"), "c\n")
        self.assertIsNone(self.on_16("app/main.pot"))

    def test_two_builds_that_renamed_the_same_chunk_ask_nobody(self):
        # each build names its files after their content: git sees one file renamed on both sides, under a name only version-16 has
        chunk = "".join(f"line {n}\n" for n in range(40))
        self.commit("version-15", "[skip-build] frontend artifacts for 1", {"app/public/assets/page-AAA.js": chunk})
        self.git("branch", "-f", "version-16", "version-15")
        self.git("push", "-q", "-f", "origin", "version-16")
        for branch, name in (("version-15", "page-BBB"), ("version-16", "page-CCC")):
            self.commit(branch, "[skip-build] frontend artifacts for 3", {
                "app/public/assets/page-AAA.js": None, f"app/public/assets/{name}.js": chunk + f"{branch}\n"})
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.on_16("app/public/assets/page-CCC.js"), chunk + "version-16\n")
        self.assertIsNone(self.on_16("app/public/assets/page-BBB.js"))
        self.assertIsNone(self.on_16("app/public/assets/page-AAA.js"))

    def test_a_release_of_the_cockpit_carries_its_pin_and_leaves_its_build(self):
        # cockpit-release.sh commits the pin and the front end it built together, under a subject of its own
        chunk = "".join(f"line {n}\n" for n in range(40))
        self.commit("version-15", "feat: a page", {"frontend/package.json": '{"cockpit": "1"}\n'})
        self.commit("version-15", "[skip-build] frontend artifacts for 1", {
            "app/public/assets/page-AAAA_-11.js": chunk, "app/www/app.html": "page-AAAA_-11.js\n"})
        self.git("branch", "-f", "version-16", "version-15")
        self.git("push", "-q", "-f", "origin", "version-16")
        self.commit("version-16", "[skip-build] frontend artifacts for 2", {"app/public/assets/page-AAAA_-11.js": None,
            "app/public/assets/page-CCCCCCCC.js": chunk + "of 16\n", "app/www/app.html": "page-CCCCCCCC.js\n"})
        self.commit("version-15", "build(app): bump cockpit pin -> 458f30826 + rebuild", {
            "app/public/assets/page-AAAA_-11.js": None, "app/public/assets/page-BBBBBBBB.js": chunk + "of 15\n",
            "app/www/app.html": "page-BBBBBBBB.js\n", "frontend/package.json": '{"cockpit": "2"}\n'})
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.on_16("frontend/package.json"), '{"cockpit": "2"}\n', "the pin is a source: it is carried")
        self.assertEqual(self.on_16("app/www/app.html"), "page-CCCCCCCC.js\n")
        self.assertEqual(self.on_16("app/public/assets/page-CCCCCCCC.js"), chunk + "of 16\n")
        self.assertIsNone(self.on_16("app/public/assets/page-BBBBBBBB.js"))
        self.assertIsNone(self.on_16("app/public/assets/page-AAAA_-11.js"))

    def test_a_catalogue_is_merged_entry_by_entry(self):
        self.commit("version-16", "i18n", {"app/locale/fr.po": PO.format(bill="Facture 16", total="Total 16")})
        self.commit("version-15", "i18n", {"app/locale/fr.po": PO.format(bill="Note", total="Total")
            + '\nmsgid "New"\nmsgstr "Neuf"\n'})
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        found = {key[1]: dict(value)["msgstr"] for key, value, _block in tool.po_blocks(self.on_16("app/locale/fr.po"))}
        self.assertEqual((found["Bill"], found["Total"], found["New"]), ("Note", "Total 16", "Neuf"))

    def test_a_definition_is_merged_field_by_field(self):
        self.commit("version-16", "x", {"app/x.json": doctype(extra={"of_16": "Check"}, title={"reqd": 1})})
        self.commit("version-15", "x", {"app/x.json": doctype(extra={"of_15": "Int"}, title={"hidden": 1})})
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        merged = json.loads(self.on_16("app/x.json"))
        self.assertEqual(sorted(merged["field_order"]), ["of_15", "of_16", "title"])
        self.assertEqual([field["fieldname"] for field in merged["fields"]], merged["field_order"])
        title = next(field for field in merged["fields"] if field["fieldname"] == "title")
        self.assertEqual((title["reqd"], title["hidden"]), (1, 1))
        self.assertGreater(merged["modified"], "2026-01-01", "a site reads a definition again only when its date moves")


class TestWhatIsLeftToAPerson(CarryCase):
    def collide(self):
        self.commit("version-16", "one", {"app/a.py": "one = 16\n\n\n\ntwo = 2\n"})
        self.commit("version-15", "fix: one", {"app/a.py": "one = 15\n\n\n\ntwo = 2\n", "app/b.py": "b = 1\n"})

    def test_a_collision_names_the_file_and_pushes_nothing(self):
        self.collide()
        code, said = self.run_tool("--push")
        self.assertEqual(code, 1)
        self.assertIn("app/a.py", said)
        self.assertNotIn("app/b.py", said)
        self.assertIsNone(self.on_16("app/b.py"))

    def test_one_key_changed_on_both_sides_is_not_guessed(self):
        self.commit("version-16", "x", {"app/x.json": doctype(title={"label": "Name"})})
        self.commit("version-15", "x", {"app/x.json": doctype(title={"label": "Heading"})})
        code, said = self.run_tool("--push")
        self.assertEqual((code, "app/x.json" in said), (1, True), said)

    def test_the_files_are_opened_settled_and_closed(self):
        self.collide()
        work = self.root / "work"
        self.assertEqual(self.run_tool("--open", work)[0], 1)
        opened = work / "files" / "app" / "a.py"
        self.assertIn("<<<<<<< version-16", opened.read_text())
        code, said = self.run_tool("--close", work, "--push")
        self.assertEqual((code, "conflict marker" in said), (1, True), "a file left as it was is refused")
        opened.write_text("one = 31\n\n\n\ntwo = 2\n")
        code, said = self.run_tool("--close", work, "--push")
        self.assertEqual(code, 0, said)
        self.assertEqual((self.on_16("app/a.py"), self.on_16("app/b.py")), ("one = 31\n\n\n\ntwo = 2\n", "b = 1\n"))
        self.assertIn("up to date", self.run_tool()[1])

    def test_a_file_version_16_dropped_and_version_15_fixed_is_left_and_can_be_dropped(self):
        self.commit("version-16", "gone", {"app/a.py": None})
        self.commit("version-15", "fix", {"app/a.py": "one = 15\n"})
        work = self.root / "work"
        self.assertEqual(self.run_tool("--open", work)[0], 1)
        (work / "files" / "app" / "a.py").unlink()
        code, said = self.run_tool("--close", work, "--push")
        self.assertEqual(code, 0, said)
        self.assertIsNone(self.on_16("app/a.py"))

    def test_a_type_that_went_to_another_app_and_changed_in_version_15_stops_the_carry(self):
        """Its definition is in another repository on version-16: only a person can take the change there. A new type that
        looks like it does not receive the change in its place either."""
        for near in ({}, {"app/y.json": doctype(name="Y")}):
            with self.subTest(near=list(near)):
                self.commit("version-16", "x goes to the other app", near or {"app/x.json": None})
                self.commit("version-15", "a field", {"app/x.json": doctype(extra={f"colour_{len(near)}": "Data"})})
                code, said = self.run_tool("--push")
                self.assertEqual((code, "app/x.json" in said), (1, True), said)
                self.assertIsNone(self.on_16("app/x.json"))
                self.assertNotIn("colour", self.on_16("app/y.json") or "")

    def test_a_type_that_only_moved_within_its_app_still_receives_the_change(self):
        self.commit("version-16", "x moves", {"app/x.json": None, "app/other/x.json": doctype(module="Other")})
        self.commit("version-15", "a field", {"app/x.json": doctype(extra={"colour": "Data"})})
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        self.assertIn("colour", self.on_16("app/other/x.json"))

    def test_the_change_of_a_dropped_type_is_closed_once_a_person_took_it(self):
        self.commit("version-16", "x goes to the other app", {"app/x.json": None, "app/y.json": doctype(name="Y")})
        self.commit("version-15", "a field", {"app/x.json": doctype(extra={"colour": "Data"})})
        work = self.root / "work"
        self.assertEqual(self.run_tool("--open", work)[0], 1)
        self.assertIn("colour", (work / "files" / "app" / "x.json").read_text())
        (work / "files" / "app" / "x.json").unlink()
        code, said = self.run_tool("--close", work, "--push")
        self.assertEqual(code, 0, said)
        self.assertIsNone(self.on_16("app/x.json"))
        self.assertNotIn("colour", self.on_16("app/y.json"))

    def test_a_type_that_went_to_another_app_and_did_not_change_stays_there(self):
        self.commit("version-16", "x goes to the other app", {"app/x.json": None})
        self.commit("version-15", "elsewhere", {"app/a.py": "one = 15\n\n\n\ntwo = 2\n"})
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        self.assertIsNone(self.on_16("app/x.json"))

    def test_a_merge_that_does_not_read_is_not_pushed(self):
        self.commit("version-15", "broken", {"app/c.py": "def broken(:\n"})
        code, said = self.run_tool("--push")
        self.assertEqual((code, "app/c.py: SyntaxError" in said), (1, True), said)
        self.assertIsNone(self.on_16("app/c.py"))

    def test_the_settings_of_typescript_may_hold_comments_and_another_json_may_not(self):
        # 27.12.2026: the merge of an upstream brought a `tsconfig.sheets.json` with comments, and the carry stopped on it
        commented = '{\n  // strict for the new code only\n  "extends": "./tsconfig.json"\n}\n'
        self.commit("version-15", "settings", {"tsconfig.sheets.json": commented})
        code, said = self.run_tool("--push")
        self.assertEqual(code, 0, said)
        self.assertEqual(self.on_16("tsconfig.sheets.json"), commented)
        self.commit("version-15", "broken", {"app/y.json": commented})
        code, said = self.run_tool("--push")
        self.assertEqual((code, "app/y.json: JSONDecodeError" in said), (1, True), said)

    def test_a_branch_someone_moved_meanwhile_is_never_overwritten(self):
        self.collide()
        work = self.root / "work"
        self.run_tool("--open", work)
        (work / "files" / "app" / "a.py").write_text("one = 31\n")
        self.commit("version-16", "meanwhile", {"app/engine.py": "major = 17\n"})
        code, said = self.run_tool("--close", work, "--push")
        self.assertEqual(code, 2, said)
        self.assertEqual(self.on_16("app/engine.py"), "major = 17\n")


BUILD = "name: build-frontend\non:\n  workflow_dispatch:\n  push:\njobs:\n  build:\n    runs-on: ubuntu-latest\n"
GUARD = "    if: ${{ github.actor != 'github-actions[bot]' }}\n"


class TestTheFrontEndOf16IsBuilt(CarryCase):
    """The step of carry-to-16.yml that asks for a build, run as it is written, with a `gh` that only notes the call."""

    def setUp(self):
        super().setUp()
        self.commit("version-16", "its build", {".github/workflows/build-frontend.yml": BUILD})
        step = WORKFLOW.read_text(encoding="utf-8").split("- name: Build the front end of version-16", 1)[1]
        self.step = textwrap.dedent(step.split("run: |\n", 1)[1].split("      - name:", 1)[0])
        self.calls = self.root / "calls"
        gh = self.root / "bin" / "gh"
        gh.parent.mkdir()
        gh.write_text(f'#!/bin/sh\necho "$@" >> "{self.calls}"\n')
        gh.chmod(0o755)

    def asked(self, path):
        self.calls.unlink(missing_ok=True)
        before = self.git("rev-parse", "origin/version-16").strip()
        self.commit("version-16", f"carried: {path}", {path: "changed\n"})
        env = dict(os.environ, BEFORE=before, GITHUB_REPOSITORY="bvisible/app", RUNNER_TEMP=str(self.root),
            PATH=f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}")
        self.ran = subprocess.run(["bash", "-e", "-c", self.step], cwd=self.repo, env=env, capture_output=True, text=True)
        return self.calls.read_text() if self.calls.exists() else ""

    def test_a_source_of_the_page_asks_for_a_build(self):
        # builder/neoffice_editor: our extension of Builder's editor, compiled by the same workflow
        for path in ("frontend/src/a.vue", "roster/src/a.vue", "desk/src/a.vue", "builder/neoffice_editor/src/a.ts",
                "package.json", "yarn.lock",
                # Commera: its dashboard, the plugins and the kit it compiles, and what its Tailwind sheet is made from
                "dashboard/src/a.vue", "core_plugins/a/plugin.ts", "packages/plugin-kit/a.ts",
                "commera/builder_plugin/a.ts", "commera/templates/a.html", "commera/public/js/a.js",
                # The till of POSNext, and the two folders Raven's page is made from
                "POS/src/a.vue", "apps/web/src/a.tsx", "packages/lib/a.ts"):
            with self.subTest(path=path):
                self.assertEqual(
                    self.asked(path), "workflow run build-frontend.yml -R bvisible/app --ref version-16\n"
                )

    def test_what_the_build_does_not_read_asks_for_none(self):
        for path in ("app/a.py", "app/public/frontend/a.js", "pos_next/public/pos/assets/index-a1b2c3d4.js", "builder/public/builder_plugins/neoffice_editor/main.js",
                "commera/events/delivery.py", "commera/public/commera/assets/index-a1b2c3d4.js"):
            with self.subTest(path=path):
                self.assertEqual(self.asked(path), "")
                self.assertEqual(self.ran.returncode, 0, self.ran.stderr)

    def test_a_build_the_robot_cannot_start_on_16_is_said_instead_of_skipped(self):
        # A run asked for by the carry has the robot for actor: the guard of a workflow answers « skipped », which looks fine, and
        # a workflow without `workflow_dispatch` is refused. version-16 keeps its own `.github/`: a fix on version-15 is not enough.
        for build in (BUILD.replace("    runs-on", GUARD + "    runs-on"), BUILD.replace("  workflow_dispatch:\n", "")):
            with self.subTest(build=build):
                self.commit("version-16", "a build it cannot start", {".github/workflows/build-frontend.yml": build})
                self.assertEqual(self.asked(f"frontend/src/{len(build)}.vue"), "")
                self.assertNotEqual(self.ran.returncode, 0)
                self.assertIn("build-frontend.yml of version-16", (self.root / "not-built").read_text())
                self.assertEqual(self.asked(f"app/{len(build)}.py"), "")
                self.assertEqual(self.ran.returncode, 0, "nothing of the page changed: nothing to say")

    def test_a_guard_that_lets_an_asked_build_through_is_fine(self):
        let_through = GUARD.replace("github.actor", "github.event_name == 'workflow_dispatch' || github.actor")
        build = BUILD.replace("    runs-on", let_through + "    runs-on")
        self.commit("version-16", "a guard on pushes only", {".github/workflows/build-frontend.yml": build})
        self.assertIn("workflow run build-frontend.yml", self.asked("frontend/src/a.vue"))

    def test_two_equal_branches_share_their_build(self):
        # version-16 went forward to version-15 as it is: what version-15 compiled came with it
        self.commit("version-15", "a build it cannot start", {".github/workflows/build-frontend.yml": GUARD})
        before = self.git("rev-parse", "origin/version-16").strip()
        self.git("push", "-q", "--force", "origin", "origin/version-15:refs/heads/version-16")
        self.git("fetch", "-q", "origin")
        env = dict(os.environ, BEFORE=before, GITHUB_REPOSITORY="bvisible/app", RUNNER_TEMP=str(self.root),
            PATH=f"{self.root / 'bin'}{os.pathsep}{os.environ['PATH']}")
        ran = subprocess.run(["bash", "-e", "-c", self.step], cwd=self.repo, env=env, capture_output=True, text=True)
        self.assertEqual(ran.returncode, 0, ran.stderr)


if __name__ == "__main__":
    unittest.main()
