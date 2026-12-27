"""French sets a NON-BREAKING space before « ? ! : ; » » and after « « » (neoffice-maintenance#3680).

A plain space lets the browser cut the line there: on 2.12.2026 the Finance welcome showed a lone « ? » at the start of a
line. The nightly translator writes the right space (`french_spaces`), and this check refuses a new or changed
translation that does not.
"""

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import french_spaces as fs  # noqa: E402

NBSP = " "
HEADER = 'msgid ""\nmsgstr ""\n"Language: fr\\n"\n"Content-Type: text/plain; charset=UTF-8\\n"\n\n'


def entry(msgid, msgstr, context=None):
    ctx = f'msgctxt "{context}"\n' if context else ""
    return f'{ctx}msgid "{msgid}"\nmsgstr "{msgstr}"\n\n'


class TestTheRule(unittest.TestCase):
    def test_a_plain_space_before_the_signs_becomes_a_non_breaking_one(self):
        for sign in "?!:;»":
            with self.subTest(sign=sign):
                self.assertEqual(fs.french_spaces(f"Continuer {sign}"), f"Continuer{NBSP}{sign}")

    def test_a_plain_space_after_the_opening_quote_becomes_a_non_breaking_one(self):
        self.assertEqual(fs.french_spaces("Le « Genre » est requis"), f"Le «{NBSP}Genre{NBSP}» est requis")

    def test_a_placeholder_a_tag_a_url_and_an_entity_are_never_entered(self):
        text = (
            'Voir {{ a ? b : c }} et {% if x %} puis <a href="https://x.ch/a ?b" title="a : b ; c">lien</a> '
            "et %(name)s%s {0}{name} http://ex.ch/a:b?c=1;d=2 &amp; &#39;"
        )
        self.assertEqual(fs.french_spaces(text), text)

    def test_a_placeholder_does_not_hide_the_sign_that_follows_it(self):
        self.assertEqual(fs.french_spaces("{0} : %s ; <b>x</b> ?"), f"{{0}}{NBSP}: %s{NBSP}; <b>x</b>{NBSP}?")

    def test_a_time_a_code_colon_and_a_sign_without_a_space_stay_as_they_are(self):
        for text in ("Heure 12:30", "http://exemple.ch", "a:b", "Quoi?", "Nom:", "«Genre»", "l'étape 2 sur 3"):
            with self.subTest(text=text):
                self.assertEqual(fs.french_spaces(text), text)

    def test_the_edges_and_an_existing_non_breaking_space_are_kept(self):
        for text in (" ?", "  :", f"Nom{NBSP}: ", f"«{NBSP}Genre{NBSP}»", "Nom ", " Nom"):
            with self.subTest(text=text):
                self.assertEqual(fs.french_spaces(text), text)
        self.assertEqual(fs.french_spaces("Nom : "), f"Nom{NBSP}: ")

    def test_it_is_idempotent(self):
        once = fs.french_spaces("a ? b ! c : d ; « e » f")
        self.assertEqual(fs.french_spaces(once), once)

    def test_plain_french_spaces_names_what_is_left(self):
        self.assertEqual(fs.plain_french_spaces(f"Nom{NBSP}: «{NBSP}x{NBSP}»"), [])
        self.assertEqual(len(fs.plain_french_spaces("Nom : « x » {{ a ? b }}")), 3)

    def test_only_french_catalogues_have_the_rule(self):
        for locale, expected in (("fr", True), ("fr_CH", True), ("FR", True), ("de", False), ("fra", False), ("", False)):
            with self.subTest(locale=locale):
                self.assertEqual(fs.is_french(locale), expected)


class TestReadingACatalogue(unittest.TestCase):
    def test_every_form_of_a_msgstr_is_read_with_its_line(self):
        text = (
            HEADER
            + 'msgctxt "Ctx"\nmsgid "A ?"\nmsgstr "A ?"\n\n'
            + '#. comment\nmsgid "B"\nmsgid_plural "Bs"\nmsgstr[0] "Un "\n"B ?"\nmsgstr[1] "Des B"\n\n'
            + '#~ msgid "gone"\n#~ msgstr "disparu ?"\n'
        )
        self.assertEqual(
            [(ctx, msgid, form, msgstr) for _line, ctx, msgid, form, msgstr in fs.read_msgstrs(text)],
            [
                (None, "", 0, "Language: fr\nContent-Type: text/plain; charset=UTF-8\n"),
                ("Ctx", "A ?", 0, "A ?"),
                (None, "B", 0, "Un B ?"),
                (None, "B", 1, "Des B"),
            ],
        )
        self.assertEqual([line for line, *_ in fs.read_msgstrs(text)][1], 8)


class TestAWrappedKeyIsReadWhole(unittest.TestCase):
    """polib and Babel wrap a long msgid or msgctxt over several lines: two such entries must not read as one key."""

    TEXT = (
        HEADER
        + 'msgctxt "Long "\n"context"\nmsgid ""\n"First half "\n"second half ?"\nmsgstr "A ?"\n\n'
        + 'msgid ""\n"Other long "\n"msgid"\nmsgstr "B ?"\n\n'
    )

    def test_a_wrapped_msgid_and_msgctxt_are_joined(self):
        self.assertEqual(
            [(ctx, msgid, msgstr) for _line, ctx, msgid, _form, msgstr in fs.read_msgstrs(self.TEXT)][1:],
            [("Long context", "First half second half ?", "A ?"), (None, "Other long msgid", "B ?")],
        )

    def test_two_wrapped_entries_are_two_defects_and_the_header_is_none(self):
        found = fs.defects(self.TEXT)
        self.assertEqual(
            sorted(found), [("", "Other long msgid", 0), ("Long context", "First half second half ?", 0)]
        )


class TestTheCheck(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def write(self, name, body):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(HEADER + body, encoding="utf-8")
        return str(path)

    def run_check(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = fs.main(list(argv))
        return code, out.getvalue()

    def test_a_catalogue_with_a_plain_space_fails_and_names_the_entry(self):
        po = self.write("fr.po", entry("Continue ?", "Continuer ?"))
        code, out = self.run_check(po)
        self.assertEqual(code, 1, out)
        self.assertIn("::error", out)
        self.assertIn("Continue ?", out)

    def test_a_typeset_catalogue_passes(self):
        po = self.write("fr.po", entry("Continue ?", f"Continuer{NBSP}?"))
        self.assertEqual(self.run_check(po)[0], 0)

    def test_a_catalogue_of_another_language_is_not_judged(self):
        po = self.write("de.po", entry("Continue ?", "Weiter ?"))
        code, out = self.run_check(po)
        self.assertEqual(code, 0, out)

    def test_against_the_committed_file_only_a_new_or_changed_translation_fails(self):
        before = self.write("before/fr.po", entry("Old ?", "Ancien ?") + entry("Edit ?", "Éditer ?"))
        after = self.write(
            "after/fr.po",
            entry("Old ?", "Ancien ?") + entry("Edit ?", "Modifier ?") + entry("New ?", "Nouveau ?"),
        )
        code, out = self.run_check("--before", before, after)
        self.assertEqual(code, 1, out)
        warnings = [line for line in out.splitlines() if line.startswith("::warning")]
        self.assertTrue(any("Old ?" in line for line in warnings), out)  # « Old ? » was already so
        errors = [line for line in out.splitlines() if line.startswith("::error")]
        self.assertEqual(len(errors), 2, out)  # the edited one and the new one
        self.assertTrue(any("Edit ?" in line for line in errors) and any("New ?" in line for line in errors), out)

    def test_a_catalogue_with_only_old_damage_passes_against_its_committed_file(self):
        before = self.write("before/fr.po", entry("Old ?", "Ancien ?"))
        after = self.write("after/fr.po", entry("Old ?", "Ancien ?"))
        code, out = self.run_check("--before", before, after)
        self.assertEqual(code, 0, out)
        self.assertIn("already so", out)

    def test_warn_only_never_fails(self):
        po = self.write("fr.po", entry("Continue ?", "Continuer ?"))
        code, out = self.run_check("--warn-only", po)
        self.assertEqual(code, 0, out)
        self.assertIn("::warning", out)


class TestTheCheckOfAPush(unittest.TestCase):
    """--base: the catalogues a push changed, judged against what they were at its base."""

    def git(self, *args):
        return subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
            cwd=self.repo, check=True, capture_output=True, text=True,
        ).stdout.strip()

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp())
        self.git("init", "-q", "-b", "main")

    def commit(self, files):
        for name, body in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(HEADER + body, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "x")
        return self.git("rev-parse", "HEAD")

    def check(self, base, *files):
        out = io.StringIO()
        cwd = Path.cwd()
        try:
            os.chdir(self.repo)
            with contextlib.redirect_stdout(out):
                code = fs.main(["--base", base, *files])
        finally:
            os.chdir(cwd)
        return code, out.getvalue()

    def test_a_new_plain_space_in_a_pushed_catalogue_fails(self):
        base = self.commit({"app/locale/fr.po": entry("Old ?", "Ancien ?")})
        self.commit({"app/locale/fr.po": entry("Old ?", "Ancien ?") + entry("New ?", "Nouveau ?")})
        code, out = self.check(base)
        self.assertEqual(code, 1, out)
        self.assertIn("New ?", out)

    def test_before_the_commit_the_file_on_the_disk_is_judged_against_the_last_commit(self):
        old = entry("Old ?", "Ancien ?")
        self.commit({"app/locale/fr.po": old})
        (self.repo / "app/locale/fr.po").write_text(HEADER + old + entry("New ?", "Nouveau ?"), encoding="utf-8")
        self.assertEqual(self.check("HEAD")[0], 0)  # nothing committed yet: the way of the CI sees nothing
        code, out = self.check("HEAD", "app/locale/fr.po")
        self.assertEqual(code, 1, out)
        self.assertIn("::error file=app/locale/fr.po,line=10::'New ?'", out)
        self.assertNotIn("::error file=app/locale/fr.po,line=7", out)

    def test_the_hook_runs_that_way(self):
        root = Path(__file__).resolve().parents[1]
        hooks = (root / ".pre-commit-hooks.yaml").read_text(encoding="utf-8")
        self.assertIn("entry: scripts/french_spaces.py --base HEAD\n", hooks)
        self.assertTrue(os.access(root / "scripts/french_spaces.py", os.X_OK))
        for line in hooks.splitlines():  # « : » inside a plain value makes the file unreadable, for every hook of it
            self.assertEqual(line.count(": "), 0 if not line.strip() else 1, line)

    def test_old_damage_alone_does_not_fail_the_push(self):
        base = self.commit({"app/locale/fr.po": entry("Old ?", "Ancien ?"), "README.md": ""})
        self.commit({"app/locale/fr.po": entry("Old ?", "Ancien ?") + entry("Fine ?", f"Bien{NBSP}?")})
        code, out = self.check(base)
        self.assertEqual(code, 0, out)

    def test_a_push_that_changes_no_catalogue_passes(self):
        base = self.commit({"app/locale/fr.po": entry("Old ?", "Ancien ?"), "a.txt": "1"})
        self.commit({"a.txt": "2"})
        code, out = self.check(base)
        self.assertEqual(code, 0, out)

    def test_a_catalogue_of_another_language_is_not_read(self):
        base = self.commit({"a.txt": "1"})
        self.commit({"app/locale/de.po": entry("New ?", "Neu ?")})
        self.assertEqual(self.check(base)[0], 0)


if __name__ == "__main__":
    unittest.main()
