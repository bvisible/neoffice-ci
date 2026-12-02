"""The translator must never write a translation identical to its source.

Frappe merges every installed app's catalogue into ONE flat dict, in
installation order, last app winning. So a catalogue answering "System Manager"
for "System Manager" does not say nothing: it ERASES the real translation
another app ships, on every screen of the site.

Measured on the dev instance on 2026-09-10: 1345 msgids where two installed apps
disagree, 43 of them decided by an identity -- "System Manager" (disputed by 29
apps), "ID", "Stock Entry", "Stock Manager", "POS"… all read in English by the
whole fleet because one catalogue said the English word back
(neoffice-maintenance#335).

An empty msgstr says the same thing at no cost: the screen falls back to the
source text either way, and another app's translation is free to apply.
"""

import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import polib

sys.path.insert(0, str(Path(__file__).resolve().parent))

import translate_po  # noqa: E402


def _answer(pairs):
    """Fake the model: return this exact JSON array."""
    import json

    return json.dumps([{"i": i, "t": t} for i, t in pairs])


class TestIdentityIsRefused(unittest.TestCase):
    def _translate(self, items, answers):
        with patch.object(translate_po, "_claude", return_value=_answer(answers)):
            return translate_po.translate_batch(items, "fr", "sonnet")

    def test_an_identity_is_dropped(self):
        got = self._translate(["System Manager"], [(0, "System Manager")])
        self.assertEqual(got, {}, "an identity must never be written")

    def test_an_identity_differing_only_by_surrounding_space_is_dropped(self):
        got = self._translate(["Notes"], [(0, "  Notes  ")])
        self.assertEqual(got, {})

    def test_a_real_translation_still_passes(self):
        got = self._translate(["Stock Entry"], [(0, "Écriture de stock")])
        self.assertEqual(got, {0: "Écriture de stock"})

    def test_a_case_change_is_a_real_translation(self):
        """`email` -> `E-mail` differs, and differing is the whole point."""
        got = self._translate(["email"], [(0, "E-mail")])
        self.assertEqual(got, {0: "E-mail"})

    def test_the_batch_keeps_the_good_ones_around_a_refused_identity(self):
        got = self._translate(
            ["Stock Entry", "System Manager", "Table"],
            [(0, "Écriture de stock"), (1, "System Manager"), (2, "Tableau")],
        )
        self.assertEqual(got, {0: "Écriture de stock", 2: "Tableau"})

    def test_a_placeholder_mismatch_is_still_refused(self):
        """The guard that already existed must survive the new one."""
        got = self._translate(["Hello {0}"], [(0, "Bonjour")])
        self.assertEqual(got, {})


LIMIT_REPLY = {"is_error": True, "result": "You've hit your weekly limit · resets Sep 28, 8pm (UTC)"}


def _cli(returncode=0, stdout="", stderr=""):
    """What `subprocess.run` hands back for one call of the Claude CLI."""
    return subprocess.CompletedProcess(["claude"], returncode, stdout, stderr)


def _limit_cli():
    """The limit as the CLI reports it: on STDOUT, as JSON, with a non-zero exit and an empty stderr."""
    return _cli(returncode=1, stdout=json.dumps(LIMIT_REPLY))


def _ok_cli(pairs):
    """A successful call whose model answer is the JSON array of `pairs`."""
    return _cli(stdout=json.dumps({"is_error": False, "result": _answer(pairs)}))


class TestTheCallReportsAnAccountLimit(unittest.TestCase):
    """`_claude` tells a usage limit from any other failure (#827).

    The CLI writes its error on STDOUT and leaves stderr empty. The translator read stderr only, so a
    limit was logged as « claude exited 1: » with nothing after it and treated like a transient failure.
    """

    def _call(self, completed):
        with patch.object(translate_po.subprocess, "run", return_value=completed):
            return translate_po._claude("prompt", "sonnet")

    def test_a_limit_on_stdout_with_a_non_zero_exit_is_recognised(self):
        with self.assertRaises(translate_po.AccountLimitError) as caught:
            self._call(_limit_cli())
        self.assertIn("weekly limit", str(caught.exception))
        self.assertIn("resets Sep 28", str(caught.exception))

    def test_a_limit_reported_with_a_zero_exit_is_recognised(self):
        with self.assertRaises(translate_po.AccountLimitError):
            self._call(_cli(returncode=0, stdout=json.dumps(LIMIT_REPLY)))

    def test_a_plain_text_limit_message_is_recognised(self):
        with self.assertRaises(translate_po.AccountLimitError):
            self._call(_cli(returncode=1, stdout="Claude usage limit reached. Your limit will reset at 8pm (UTC)"))

    def test_another_failure_is_not_taken_for_a_limit(self):
        with self.assertRaises(translate_po.ClaudeCallError) as caught:
            self._call(_cli(returncode=1, stderr="Invalid API key"))
        self.assertNotIsInstance(caught.exception, translate_po.AccountLimitError)
        self.assertIn("Invalid API key", str(caught.exception))

    def test_a_dropped_connection_is_not_taken_for_a_limit(self):
        with self.assertRaises(translate_po.ClaudeCallError) as caught:
            self._call(_cli(returncode=1, stdout=json.dumps({"is_error": True, "result": "Connection reset by peer"})))
        self.assertNotIsInstance(caught.exception, translate_po.AccountLimitError)

    def test_a_good_answer_that_says_resets_is_not_a_limit(self):
        """A string of the app may say « resets »: only a FAILED call is ever scanned."""
        answer = _answer([(0, "Réinitialise le filtre (resets the filter)")])
        got = self._call(_cli(stdout=json.dumps({"is_error": False, "result": answer})))
        self.assertEqual(got, answer)

    def test_a_missing_cli_or_a_timeout_is_a_failed_call(self):
        for error in (FileNotFoundError("claude"), subprocess.TimeoutExpired("claude", 300)):
            with patch.object(translate_po.subprocess, "run", side_effect=error):
                with self.assertRaises(translate_po.ClaudeCallError):
                    translate_po._claude("prompt", "sonnet")

    def test_a_verbose_reply_is_read_by_its_last_result(self):
        messages = [{"type": "system"}, {"type": "result", "is_error": False, "result": "[]"}]
        self.assertEqual(self._call(_cli(stdout=json.dumps(messages))), "[]")


class TestTheNightFailsWhenNothingCanBeTranslated(unittest.TestCase):
    """`main()`'s exit code: a limit, or a run where every call failed, must not stay green (#827).

    Measured on 2026-09-27 and 28: the nightly translation of a fleet app ended green with 0 of 189
    strings filled, the account being at its weekly limit; the run of the 29th, after the reset, filled
    172 of 189. Nothing told anybody in between.
    """

    BATCHES = 3  # msgids in the file, translated one per batch

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "fr.po"
        po = polib.POFile()
        po.metadata = {"Language": "fr", "Content-Type": "text/plain; charset=UTF-8"}
        for i in range(self.BATCHES):
            po.append(polib.POEntry(msgid=f"Item {i}", msgstr=""))
        po.save(str(self.path))

    def _run(self, side_effect):
        """(exit code, everything printed, subprocess.run mock) of one `main()` on the file above."""
        argv = ["translate_po.py", str(self.path), "--locale", "fr", "--batch", "1"]
        out = io.StringIO()
        with patch.object(sys, "argv", argv), patch.object(
            translate_po.subprocess, "run", side_effect=side_effect
        ) as run, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = translate_po.main()
        return code, out.getvalue(), run

    def _filled(self):
        return {e.msgid: e.msgstr for e in polib.pofile(str(self.path)) if e.msgstr}

    def test_a_reached_limit_fails_the_run_once_with_its_reason(self):
        code, output, run = self._run(lambda *a, **k: _limit_cli())
        self.assertEqual(code, 1)
        self.assertIn("limit", output.lower())
        self.assertIn("resets Sep 28", output)
        self.assertEqual(run.call_count, 1, "the run must stop at the first batch, not ask twice")
        self.assertEqual(self._filled(), {})

    def test_a_limit_met_after_some_batches_keeps_what_was_filled(self):
        replies = [_ok_cli([(0, "Élément 0")]), _limit_cli()]
        code, output, run = self._run(lambda *a, **k: replies.pop(0))
        self.assertEqual(code, 1)
        self.assertEqual(run.call_count, 2)
        self.assertEqual(self._filled(), {"Item 0": "Élément 0"})

    def test_a_run_where_every_call_fails_fails(self):
        code, output, run = self._run(lambda *a, **k: _cli(returncode=1, stderr="Invalid API key"))
        self.assertEqual(code, 1)
        self.assertEqual(run.call_count, self.BATCHES, "another failure must not stop the other batches")
        self.assertIn("Invalid API key", output)
        self.assertEqual(self._filled(), {})

    def test_a_good_run_is_a_success_and_writes_its_translations(self):
        replies = [_ok_cli([(0, f"Élément {i}")]) for i in range(self.BATCHES)]
        code, output, run = self._run(lambda *a, **k: replies.pop(0))
        self.assertEqual(code, 0)
        self.assertEqual(self._filled(), {f"Item {i}": f"Élément {i}" for i in range(self.BATCHES)})

    def test_a_partial_failure_is_still_a_success(self):
        replies = [_cli(returncode=1, stderr="boom"), _ok_cli([(0, "Élément 1")]), _ok_cli([(0, "Élément 2")])]
        code, output, run = self._run(lambda *a, **k: replies.pop(0))
        self.assertEqual(code, 0)
        self.assertEqual(self._filled(), {"Item 1": "Élément 1", "Item 2": "Élément 2"})

    def test_an_answer_with_nothing_safe_to_write_is_still_a_success(self):
        """The model answered: every string was an identity and got dropped. That is not a failed run."""
        replies = [_ok_cli([(0, f"Item {i}")]) for i in range(self.BATCHES)]
        code, output, run = self._run(lambda *a, **k: replies.pop(0))
        self.assertEqual(code, 0)
        self.assertEqual(self._filled(), {})

    def test_nothing_to_translate_is_a_success_without_calling_the_model(self):
        po = polib.POFile()
        po.metadata = {"Language": "fr"}
        po.append(polib.POEntry(msgid="Done", msgstr="Fait"))
        po.save(str(self.path))
        code, output, run = self._run(lambda *a, **k: self.fail("the model must not be called"))
        self.assertEqual(code, 0)
        self.assertEqual(run.call_count, 0)


class TestTheRealCommandLine(unittest.TestCase):
    """The same, through a real subprocess: a stand-in `claude` on the PATH prints what the CLI prints.

    The stand-in records every call, so a run that stops at the first batch (a limit) is told apart from
    one that went on asking (any other failure): the text of the message alone would not tell them apart.
    """

    MSGIDS = 3  # one batch each

    def _fake_cli(self, directory, reply, exit_code=0):
        """A `claude` that logs its arguments, prints `reply` on stdout and exits with `exit_code`."""
        calls = Path(directory) / "calls.txt"
        script = Path(directory) / "claude"
        script.write_text(
            "#!/bin/sh\n"
            f'printf "%s\\n" "$@" >> "{calls}"\n'
            f"cat <<'EOF'\n{reply}\nEOF\n"
            f"exit {exit_code}\n",
            encoding="utf-8",
        )
        script.chmod(script.stat().st_mode | stat.S_IEXEC)
        return calls

    def _main(self, directory):
        po = Path(directory) / "fr.po"
        file = polib.POFile()
        file.metadata = {"Language": "fr"}
        for i in range(self.MSGIDS):
            file.append(polib.POEntry(msgid=f"Save {i}", msgstr=""))
        file.save(str(po))
        out = io.StringIO()
        env = dict(os.environ, PATH=f"{directory}{os.pathsep}{os.environ['PATH']}")
        argv = ["translate_po.py", str(po), "--locale", "fr", "--batch", "1"]
        with patch.dict(os.environ, env), patch.object(sys, "argv", argv):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = translate_po.main()
        return code, out.getvalue(), po

    def test_the_limit_printed_by_the_cli_fails_the_run_at_the_first_batch(self):
        with tempfile.TemporaryDirectory() as directory:
            calls = self._fake_cli(directory, json.dumps(dict(LIMIT_REPLY, type="result")), exit_code=1)
            code, output, po = self._main(directory)
            self.assertEqual(code, 1, output)
            self.assertIn("account limit reached", output)
            self.assertIn("resets Sep 28", output)
            arguments = calls.read_text(encoding="utf-8").split()
            self.assertEqual(arguments.count("-p"), 1, "the run asked again after the limit")
            self.assertEqual(arguments[arguments.index("--output-format") + 1], "json")
            self.assertEqual([e.msgstr for e in polib.pofile(str(po))], [""] * self.MSGIDS)

    def test_any_other_failure_of_the_cli_goes_on_asking_and_then_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            calls = self._fake_cli(directory, "something went wrong", exit_code=1)
            code, output, _ = self._main(directory)
            self.assertEqual(code, 1, output)
            self.assertNotIn("account limit reached", output)
            self.assertEqual(calls.read_text(encoding="utf-8").split().count("-p"), self.MSGIDS)

    def test_a_good_reply_printed_by_the_cli_is_written(self):
        with tempfile.TemporaryDirectory() as directory:
            answer = json.dumps({"type": "result", "is_error": False, "result": _answer([(0, "Enregistrer")])})
            self._fake_cli(directory, answer)
            code, output, po = self._main(directory)
            self.assertEqual(code, 0, output)
            self.assertEqual([e.msgstr for e in polib.pofile(str(po))], ["Enregistrer"] * self.MSGIDS)


def _po(path, entries):
    """Write a PO file. Each entry is (msgid, msgstr) or (msgid, msgstr, msgctxt)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    catalogue = polib.POFile()
    catalogue.metadata = {"Language": "fr", "Content-Type": "text/plain; charset=UTF-8"}
    for entry in entries:
        msgid, msgstr, *rest = entry
        catalogue.append(polib.POEntry(msgid=msgid, msgstr=msgstr, msgctxt=rest[0] if rest else None))
    catalogue.save(str(path))
    return path


class TestTheCoreSpeaksFirst(unittest.TestCase):
    """A bare msgid the bench already translates is left EMPTY, not translated again (#619).

    Frappe merges every app's catalogue into one dictionary, last app winning, so a bare msgid this app
    translates replaces the core's word on every screen: « Solde » read « Équilibre » and « Commande »
    « Ordre » across the whole desk of an instance, because a fitness app said so. The night used to
    translate every empty msgstr, the core's words included, so deleting such an entry from an app's
    catalogue lasted until the next night. An empty value is ignored by Frappe: the desk keeps the
    core's word, and the core can correct it later without a stale copy overriding the correction.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.bench = Path(self._tmp.name) / "frappe-bench"
        self.apps = self.bench / "apps"
        _po(
            self.apps / "frappe" / "frappe" / "locale" / "fr.po",
            [
                ("Save", "Enregistrer"),
                ("Back", "Retour"),
                ("Group Class", "Group Class"),  # an identity: the English word said back
            ],
        )
        self.target = _po(
            self.apps / "myapp" / "myapp" / "locale" / "fr.po",
            [("Save", ""), ("Brand new", ""), ("Group Class", "")],
        )

    def _core_entry(self, app, entries):
        return _po(self.apps / app / app / "locale" / "fr.po", entries)

    def _run(self, *extra, path=None):
        """(exit code, output, msgids the model was asked for) of one `main()` on the target file."""
        asked = []

        def model(command, **kwargs):
            prompt = command[command.index("-p") + 1]
            items = json.loads(prompt.split("Translate these items:\n", 1)[1])
            asked.extend(item["s"] for item in items)
            answer = json.dumps([{"i": item["i"], "t": "FR " + item["s"]} for item in items], ensure_ascii=False)
            return _cli(stdout=json.dumps({"is_error": False, "result": answer}))

        argv = ["translate_po.py", str(path or self.target), "--locale", "fr", *extra]
        out = io.StringIO()
        with patch.object(sys, "argv", argv), patch.object(translate_po.subprocess, "run", side_effect=model):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = translate_po.main()
        return code, out.getvalue(), asked

    def _entries(self, path=None):
        return {(e.msgid, e.msgctxt): e.msgstr for e in polib.pofile(str(path or self.target))}

    def test_a_msgid_frappe_translates_is_not_asked_and_stays_empty(self):
        code, output, asked = self._run()
        self.assertEqual(code, 0, output)
        self.assertEqual(asked.count("Save"), 0, "the core's word must not be translated again")
        self.assertEqual(self._entries()[("Save", None)], "")
        self.assertIn("left empty", output)
        self.assertIn("'Save' (frappe)", output)

    def test_a_msgid_the_core_does_not_know_is_translated_as_before(self):
        code, output, asked = self._run()
        self.assertEqual(self._entries()[("Brand new", None)], "FR Brand new")
        self.assertIn("Brand new", asked)

    def test_the_csv_of_a_dependency_app_counts_too(self):
        csv_path = self.apps / "erpnext" / "erpnext" / "translations" / "fr.csv"
        csv_path.parent.mkdir(parents=True)
        csv_path.write_text("Customer,Client\nOrder,Commande\n", encoding="utf-8")
        _po(self.target, [("Customer", ""), ("Brand new", "")])
        code, output, asked = self._run()
        self.assertEqual(asked, ["Brand new"])
        self.assertIn("erpnext", output)

    def test_a_csv_row_with_a_context_is_no_bare_word(self):
        csv_path = self.apps / "erpnext" / "erpnext" / "translations" / "fr.csv"
        csv_path.parent.mkdir(parents=True)
        csv_path.write_text("Plan,Forfait,Subscription\n", encoding="utf-8")
        _po(self.target, [("Plan", "")])
        code, output, asked = self._run()
        self.assertEqual(asked, ["Plan"])

    def test_the_po_of_an_app_wins_over_its_csv_as_frappe_merges_them(self):
        """The CSV says a word, the PO says the identity: the merged word is the identity, which says nothing."""
        csv_path = self.apps / "erpnext" / "erpnext" / "translations" / "fr.csv"
        csv_path.parent.mkdir(parents=True)
        csv_path.write_text("Item,Article\n", encoding="utf-8")
        self._core_entry("erpnext", [("Item", "Item")])
        _po(self.target, [("Item", "")])
        code, output, asked = self._run()
        self.assertEqual(asked, ["Item"])

    def test_an_identity_in_the_core_says_nothing_so_the_model_is_asked(self):
        """`Group Class` said back in English is no word the desk has: a real translation is still wanted."""
        code, output, asked = self._run()
        self.assertIn("Group Class", asked)
        self.assertEqual(self._entries()[("Group Class", None)], "FR Group Class")

    def test_an_entry_with_a_context_is_another_key_and_is_translated_as_before(self):
        _po(self.target, [("Save", "", "Gym"), ("Save", "")])
        code, output, asked = self._run()
        self.assertEqual(asked, ["Save"], "only the entry with a context is asked")
        entries = self._entries()
        self.assertEqual(entries[("Save", "Gym")], "FR Save")
        self.assertEqual(entries[("Save", None)], "")

    def test_a_context_entry_of_the_core_is_no_bare_word(self):
        self._core_entry("erpnext", [("Stock", "Stock physique", "Warehouse")])
        _po(self.target, [("Stock", "")])
        code, output, asked = self._run()
        self.assertEqual(asked, ["Stock"])

    def test_an_obsolete_or_plural_entry_of_the_core_says_nothing(self):
        locale = self.apps / "erpnext" / "erpnext" / "locale"
        locale.mkdir(parents=True)
        catalogue = polib.POFile()
        catalogue.metadata = {"Language": "fr"}
        catalogue.append(polib.POEntry(msgid="Old", msgstr="Ancien", obsolete=True))
        catalogue.append(polib.POEntry(msgid="File", msgid_plural="Files", msgstr_plural={0: "Fichier", 1: "Fichiers"}))
        catalogue.save(str(locale / "fr.po"))
        _po(self.target, [("Old", ""), ("File", "")])
        code, output, asked = self._run()
        self.assertEqual(sorted(asked), ["File", "Old"])

    def test_the_apps_own_catalogue_is_not_the_vocabulary(self):
        csv_path = self.apps / "myapp" / "myapp" / "translations" / "fr.csv"
        csv_path.parent.mkdir(parents=True)
        csv_path.write_text("Word,Mot\n", encoding="utf-8")
        _po(self.target, [("Word", "")])
        code, output, asked = self._run()
        self.assertEqual(asked, ["Word"])

    def test_when_the_core_knows_every_empty_msgid_the_model_is_not_called_and_the_run_succeeds(self):
        _po(self.target, [("Save", ""), ("Back", "")])
        code, output, asked = self._run()
        self.assertEqual(code, 0, output)
        self.assertEqual(asked, [])
        self.assertIn("nothing to do", output)
        self.assertEqual(self._entries(), {("Save", None): "", ("Back", None): ""})

    def test_what_is_left_to_the_core_does_not_count_against_the_cap(self):
        _po(self.target, [("Save", ""), ("Back", ""), ("New A", ""), ("New B", "")])
        code, output, asked = self._run("--max", "1")
        self.assertEqual(asked, ["New A"])
        self.assertEqual(self._entries()[("New B", None)], "")

    def test_a_translation_already_there_is_never_touched(self):
        _po(self.target, [("Save", "Sauvegarder"), ("Brand new", "")])
        code, output, asked = self._run()
        self.assertEqual(self._entries()[("Save", None)], "Sauvegarder")

    def test_outside_a_bench_everything_is_translated_as_before(self):
        loose = _po(Path(self._tmp.name) / "elsewhere" / "fr.po", [("Save", ""), ("Brand new", "")])
        code, output, asked = self._run(path=loose)
        self.assertEqual(sorted(asked), ["Brand new", "Save"])
        self.assertNotIn("left empty", output)

    def test_a_broken_dependency_file_does_not_stop_the_night(self):
        broken = self.apps / "erpnext" / "erpnext" / "locale" / "fr.po"
        broken.parent.mkdir(parents=True)
        broken.write_text("this is not a PO file\nmsgid\n", encoding="utf-8")
        code, output, asked = self._run()
        self.assertEqual(code, 0, output)
        self.assertIn("Brand new", asked)

    def test_the_vocabulary_names_the_app_that_speaks_and_reads_frappe_first(self):
        self._core_entry("erpnext", [("Customer", "Client"), ("Save", "Sauvegarder")])
        vocabulary, read = translate_po.core_vocabulary(str(self.target), "fr")
        self.assertEqual(read, ["frappe", "erpnext"])
        self.assertEqual(vocabulary["Save"], ("frappe", "Enregistrer"), "the first app to speak is the one named")
        self.assertEqual(vocabulary["Customer"], ("erpnext", "Client"))
        self.assertNotIn("Group Class", vocabulary)
        self.assertNotIn("Brand new", vocabulary)

    def test_the_app_being_translated_is_not_read_as_its_own_vocabulary(self):
        vocabulary, read = translate_po.core_vocabulary(str(self.target), "fr")
        self.assertNotIn("myapp", read)


class TestAWordTheAppSaysByContextIsNotReborn(unittest.TestCase):
    """A bare msgid this catalogue also carries WITH a context is left EMPTY, not translated.

    An app whose catalogue says « Job » through a context (`Customer project`, a DocType name) removed the
    bare « Job » on purpose: the bare entry of the app loaded last replaces every other app's sense of the
    word, on every screen. The POT extractor reads a DocType label without a context, so the bare msgid
    came back, empty, at each night's merge, and the night filled it. On 2026-10-05, the first night the
    account could translate again after four days, it wrote « Poste » for it: one commit later the app's
    own test (« fr.po still translates the bare 'Job' ») had turned its deployment branch red, and it
    would have again every night.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.apps = Path(self._tmp.name) / "frappe-bench" / "apps"
        _po(self.apps / "frappe" / "frappe" / "locale" / "fr.po", [("Save", "Enregistrer")])
        self.target = _po(
            self.apps / "myapp" / "myapp" / "locale" / "fr.po",
            [
                ("Job", ""),  # the bare msgid the extractor brings back
                ("Job", "Projet", "Customer project"),  # our sense of it
                ("Jobs", ""),
                ("Jobs", "", "Field jobs"),  # our sense, not translated yet
                ("Order", "Commande"),  # a human's bare translation: never touched
                ("Order", "Ordre", "Sort"),
                ("Brand new", ""),  # nothing carries it with a context
            ],
        )

    def _run(self, *extra):
        """(exit code, output, msgids the model was asked for) of one `main()` on the target file."""
        asked = []

        def model(command, **kwargs):
            prompt = command[command.index("-p") + 1]
            items = json.loads(prompt.split("Translate these items:\n", 1)[1])
            asked.extend(item["s"] for item in items)
            answer = json.dumps([{"i": item["i"], "t": "FR " + item["s"]} for item in items], ensure_ascii=False)
            return _cli(stdout=json.dumps({"is_error": False, "result": answer}))

        argv = ["translate_po.py", str(self.target), "--locale", "fr", *extra]
        out = io.StringIO()
        with patch.object(sys, "argv", argv), patch.object(translate_po.subprocess, "run", side_effect=model):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = translate_po.main()
        return code, out.getvalue(), asked

    def _entries(self):
        return {(e.msgid, e.msgctxt): e.msgstr for e in polib.pofile(str(self.target))}

    def test_a_bare_msgid_with_a_contexted_twin_is_not_asked_and_stays_empty(self):
        code, output, asked = self._run()
        self.assertEqual(code, 0, output)
        self.assertNotIn("Job", asked)
        self.assertEqual(self._entries()[("Job", None)], "")
        self.assertIn("this app already says them through a context", output)
        self.assertIn("'Job'", output)

    def test_the_contexted_entry_itself_is_translated_as_before(self):
        code, output, asked = self._run()
        self.assertEqual(self._entries()[("Jobs", "Field jobs")], "FR Jobs")
        self.assertEqual(self._entries()[("Jobs", None)], "", "its bare twin still stays empty")

    def test_a_msgid_nothing_carries_with_a_context_is_translated_as_before(self):
        code, output, asked = self._run()
        self.assertIn("Brand new", asked)
        self.assertEqual(self._entries()[("Brand new", None)], "FR Brand new")

    def test_a_human_translation_of_a_bare_msgid_is_never_touched(self):
        self._run()
        self.assertEqual(self._entries()[("Order", None)], "Commande")
        self.assertEqual(self._entries()[("Order", "Sort")], "Ordre")

    def test_an_obsolete_contexted_entry_is_no_twin(self):
        catalogue = polib.pofile(str(self.target))
        catalogue.append(polib.POEntry(msgid="Stale", msgstr=""))
        catalogue.append(polib.POEntry(msgid="Stale", msgstr="Périmé", msgctxt="Old", obsolete=True))
        catalogue.save(str(self.target))
        code, output, asked = self._run()
        self.assertIn("Stale", asked)
        self.assertEqual(self._entries()[("Stale", None)], "FR Stale")

    def test_what_is_left_to_a_context_does_not_count_against_the_cap(self):
        # In file order the bare « Job » and « Jobs » come first: were they counted, they would take the slot.
        code, output, asked = self._run("--max", "1")
        self.assertEqual(asked, ["Jobs"], "the first entry really asked is the contexted « Jobs »")
        self.assertEqual(self._entries()[("Job", None)], "")
        self.assertEqual(self._entries()[("Jobs", None)], "")

    def test_a_word_the_core_also_has_is_reported_once_as_the_cores(self):
        _po(self.target, [("Save", ""), ("Save", "Sauvegarder", "Draft")])
        code, output, asked = self._run()
        self.assertEqual(asked, [])
        self.assertIn("'Save' (frappe)", output)
        self.assertNotIn("through a context", output)


class TestAnAppCanDeclareWhatItRemovedOnPurpose(unittest.TestCase):
    """`keep_empty.txt` lists the bare msgids the night must never fill (the 2026-10-05 night, again).

    The rule on contexted twins cannot see a word an app dropped altogether, with no twin, because another
    app's word must win (« Counter », « light »): the extractor reads a Select option without a context
    and brings the bare msgid back every night, and the night, its account back, filled it. The commit
    carried `[skip ci]`, so the app's own test said so only at the next push, and would have each night.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.locale = Path(self._tmp.name) / "frappe-bench" / "apps" / "myapp" / "myapp" / "locale"
        self.target = _po(
            self.locale / "fr.po",
            [
                ("Counter", ""),
                ("light", ""),
                ("Brand new", ""),
                ("Muted", "Silencieux"),  # a human's translation of a declared word: not ours to touch
            ],
        )

    def _declare(self, text):
        (self.locale / "keep_empty.txt").write_text(text, encoding="utf-8")

    def _run(self, *extra):
        asked = []

        def model(command, **kwargs):
            prompt = command[command.index("-p") + 1]
            items = json.loads(prompt.split("Translate these items:\n", 1)[1])
            asked.extend(item["s"] for item in items)
            answer = json.dumps([{"i": item["i"], "t": "FR " + item["s"]} for item in items], ensure_ascii=False)
            return _cli(stdout=json.dumps({"is_error": False, "result": answer}))

        argv = ["translate_po.py", str(self.target), "--locale", "fr", *extra]
        out = io.StringIO()
        with patch.object(sys, "argv", argv), patch.object(translate_po.subprocess, "run", side_effect=model):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = translate_po.main()
        return code, out.getvalue(), asked

    def _entries(self):
        return {(e.msgid, e.msgctxt): e.msgstr for e in polib.pofile(str(self.target))}

    def test_a_declared_bare_msgid_is_not_asked_and_stays_empty(self):
        self._declare("Counter\nlight\n")
        code, output, asked = self._run()
        self.assertEqual(code, 0, output)
        self.assertNotIn("light", asked)
        self.assertEqual(self._entries()[("Counter", None)], "")
        self.assertEqual(self._entries()[("light", None)], "")
        self.assertIn("removed on purpose", output)
        self.assertIn("'Counter'", output)

    def test_comments_and_blank_lines_declare_nothing(self):
        _po(self.target, [("Counter", ""), ("light", ""), ("# of items", "")])
        self._declare("# Counter is dropped on purpose\n# of items\n\n   \n  light  \n")
        code, output, asked = self._run()
        self.assertEqual(self._entries()[("light", None)], "", "surrounding space does not matter")
        self.assertEqual(self._entries()[("Counter", None)], "FR Counter", "a commented word is not declared")
        self.assertEqual(self._entries()[("# of items", None)], "FR # of items", "a line that starts with # is a comment")

    def test_the_same_word_with_a_context_is_still_translated(self):
        _po(self.target, [("Counter", "", "POS Opening")])  # no bare entry: the declaration is about the bare one
        self._declare("Counter\n")
        self._run()
        self.assertEqual(self._entries()[("Counter", "POS Opening")], "FR Counter")

    def test_a_human_translation_of_a_declared_word_is_never_touched(self):
        self._declare("Muted\n")
        self._run()
        self.assertEqual(self._entries()[("Muted", None)], "Silencieux")

    def test_what_is_not_declared_is_translated_as_before(self):
        self._declare("Counter\n")
        code, output, asked = self._run()
        self.assertIn("Brand new", asked)
        self.assertEqual(self._entries()[("Brand new", None)], "FR Brand new")

    def test_without_the_file_nothing_is_declared(self):
        code, output, asked = self._run()
        self.assertEqual(self._entries()[("Counter", None)], "FR Counter")
        self.assertNotIn("removed on purpose", output)

    def test_a_file_that_cannot_be_read_declares_nothing_and_stops_nothing(self):
        (self.locale / "keep_empty.txt").write_bytes(b"\xff\xfe not utf-8 \x80")
        code, output, asked = self._run()
        self.assertEqual(code, 0, output)
        self.assertIn("cannot read", output)
        self.assertEqual(self._entries()[("Counter", None)], "FR Counter")

    def test_what_is_declared_does_not_count_against_the_cap(self):
        self._declare("Counter\nlight\n")
        code, output, asked = self._run("--max", "1")
        self.assertEqual(asked, ["Brand new"], "the declared words come first in the file and take no slot")
        self.assertEqual(self._entries()[("light", None)], "")

    def test_a_word_declared_and_known_to_the_core_is_reported_once_as_the_cores(self):
        _po(self.locale.parents[2] / "frappe" / "frappe" / "locale" / "fr.po", [("light", "léger")])
        self._declare("light\n")
        code, output, asked = self._run()
        self.assertIn("'light' (frappe)", output)
        self.assertNotIn("removed on purpose", output)


GLOSSARY = (
    "# Words this app retired from its screens.\n"
    "\n"
    "\\bvisites?\\b\tactivité, ou intervention pour un déplacement\n"
    "\\bl['’]argent\\b\tla finance\n"  # noqa: RUF001 — the typographic apostrophe is what is searched
    "\\bpassages?\\b\n"  # no replacement given: the word is still retired
)


class TestTheWordsAnAppRetiredAreNotWrittenAgain(unittest.TestCase):
    """`glossary_<lang>.txt` lists the words an app retired: the model is told, and a translation using one is dropped.

    An app that settled its vocabulary (one word per thing on screen) rewrote hundreds of translations and guards
    them with a check of its own, in pre-commit and in CI. The night commits without pre-commit and with `[skip ci]`:
    the first time a new string said "visit", it would have written « visite » again, and only the next human push
    would have turned the app red.
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.locale = Path(self._tmp.name) / "frappe-bench" / "apps" / "myapp" / "myapp" / "locale"
        self.target = _po(
            self.locale / "fr.po",
            [
                ("Book a visit", ""),
                ("Follow the money", ""),
                ("Brand new", ""),
                ("Visit", "Visite"),  # a human's translation: the night never touches it, retired word or not
            ],
        )
        self.answers = {
            "Book a visit": "Planifier une visite",
            "Follow the money": "Suivre l’argent",  # noqa: RUF001 — the typographic apostrophe the model writes
            "Brand new": "Tout neuf",
        }

    def _declare(self, text, lang="fr"):
        (self.locale / f"glossary_{lang}.txt").write_text(text, encoding="utf-8")

    def _run(self, *extra):
        """(exit code, output, prompts sent to the model) of one `main()` on the target file."""
        prompts = []

        def model(command, **kwargs):
            prompt = command[command.index("-p") + 1]
            prompts.append(prompt)
            items = json.loads(prompt.split("Translate these items:\n", 1)[1])
            answer = json.dumps([{"i": it["i"], "t": self.answers[it["s"]]} for it in items], ensure_ascii=False)
            return _cli(stdout=json.dumps({"is_error": False, "result": answer}))

        argv = ["translate_po.py", str(self.target), "--locale", "fr", *extra]
        out = io.StringIO()
        with patch.object(sys, "argv", argv), patch.object(translate_po.subprocess, "run", side_effect=model):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = translate_po.main()
        return code, out.getvalue(), prompts

    def _entries(self):
        return {(e.msgid, e.msgctxt): e.msgstr for e in polib.pofile(str(self.target))}

    def test_the_prompt_carries_every_retired_word_and_its_replacement_as_rules(self):
        self._declare(GLOSSARY)
        code, output, prompts = self._run()
        self.assertEqual(code, 0, output)
        rules = prompts[0].split("Translate these items:\n", 1)[0]
        self.assertIn("\\bvisites?\\b", rules)
        self.assertIn("activité, ou intervention pour un déplacement", rules)
        self.assertIn("\\bl['’]argent\\b", rules)  # noqa: RUF001
        self.assertIn("la finance", rules)
        self.assertIn("\\bpassages?\\b", rules)
        self.assertNotIn("Words this app retired", rules, "a comment of the file is not a rule")
        self.assertIn("3 retired word(s)", output)

    def test_a_translation_with_a_retired_word_is_not_written_and_the_log_says_which(self):
        self._declare(GLOSSARY)
        code, output, _ = self._run()
        self.assertEqual(code, 0, output)
        self.assertEqual(self._entries()[("Book a visit", None)], "")
        self.assertEqual(self._entries()[("Follow the money", None)], "", "the typographic apostrophe is matched too")
        self.assertIn("« visite »", output)
        self.assertIn("'Book a visit'", output)
        self.assertIn("activité, ou intervention pour un déplacement", output)
        self.assertIn("« l’argent »", output)  # noqa: RUF001

    def test_the_rest_of_the_batch_is_written(self):
        self._declare(GLOSSARY)
        self._run()
        self.assertEqual(self._entries()[("Brand new", None)], "Tout neuf")

    def test_the_match_ignores_case_and_follows_the_pattern(self):
        self._declare(GLOSSARY)
        self.answers["Book a visit"] = "Visite du chantier"
        self.answers["Brand new"] = "Visiteur"  # `\bvisites?\b` is a whole word: a visitor is not a visit
        self._run()
        self.assertEqual(self._entries()[("Book a visit", None)], "")
        self.assertEqual(self._entries()[("Brand new", None)], "Visiteur")

    def test_a_human_translation_with_a_retired_word_is_never_touched(self):
        self._declare(GLOSSARY)
        self._run()
        self.assertEqual(self._entries()[("Visit", None)], "Visite")

    def test_without_the_file_there_is_no_rule_and_nothing_is_refused(self):
        code, output, prompts = self._run()
        self.assertEqual(code, 0, output)
        self.assertNotIn("RETIRED", prompts[0])
        self.assertEqual(self._entries()[("Book a visit", None)], "Planifier une visite")
        self.assertNotIn("retired word", output)

    def test_the_glossary_of_another_language_is_not_read(self):
        self._declare(GLOSSARY, lang="de")
        code, output, prompts = self._run()
        self.assertNotIn("visites?", prompts[0])
        self.assertEqual(self._entries()[("Book a visit", None)], "Planifier une visite")

    def test_a_line_that_is_not_a_regular_expression_is_named_and_the_others_still_hold(self):
        self._declare("(unclosed\twhatever\n" + GLOSSARY)
        code, output, prompts = self._run()
        self.assertEqual(code, 0, output)
        self.assertIn("glossary_fr.txt:1 is not a regular expression", output)
        self.assertNotIn("(unclosed", prompts[0])
        self.assertEqual(self._entries()[("Book a visit", None)], "")

    def test_a_file_that_cannot_be_read_retires_nothing_and_stops_nothing(self):
        (self.locale / "glossary_fr.txt").write_bytes(b"\xff\xfe not utf-8 \x80")
        code, output, _ = self._run()
        self.assertEqual(code, 0, output)
        self.assertIn("cannot read", output)
        self.assertEqual(self._entries()[("Book a visit", None)], "Planifier une visite")

    def test_translate_batch_alone_refuses_a_retired_word_like_a_placeholder_mismatch(self):
        retired = translate_po.parse_glossary(GLOSSARY, "glossary_fr.txt")
        sent = []

        def model(prompt, model_name):
            sent.append(prompt)
            return _answer([(0, "Planifier une visite"), (1, "Bonjour"), (2, "Tout neuf")])

        with patch.object(translate_po, "_claude", side_effect=model):
            got = translate_po.translate_batch(["Book a visit", "Hello {0}", "Brand new"], "fr", "haiku", retired)
        self.assertEqual(got, {2: "Tout neuf"})
        self.assertIn("activité, ou intervention pour un déplacement", sent[0])

    def test_translate_batch_without_a_glossary_asks_as_before(self):
        with patch.object(translate_po, "_claude", return_value=_answer([(0, "Planifier une visite")])) as call:
            got = translate_po.translate_batch(["Book a visit"], "fr", "haiku")
        self.assertEqual(got, {0: "Planifier une visite"})
        self.assertNotIn("RETIRED", call.call_args.args[0])


LONG_TRANSLATION = (
    "Cette phrase est volontairement longue pour dépasser la largeur de soixante-dix-huit colonnes "
    "à laquelle polib replie chaque msgstr quand il enregistre un fichier."
)

# A catalogue as the bench writes it: Babel's one-line entries next to Babel's wrapped ones (76 columns), a context,
# a msgid over several lines, a plural, an obsolete entry and flags. polib would rewrite most of it.
IN_PLACE_PO = (
    'msgid ""\n'
    'msgstr ""\n'
    '"Project-Id-Version: Test VERSION\\n"\n'
    '"Language: fr\\n"\n'
    '"MIME-Version: 1.0\\n"\n'
    '"Content-Type: text/plain; charset=utf-8\\n"\n'
    "\n"
    "#: app/a.py:1\n"
    'msgid "Long one"\n'
    f'msgstr "{LONG_TRANSLATION}"\n'
    "\n"
    "#: app/b.py:2\n"
    "#, python-brace-format\n"
    'msgid "Wrapped {0}"\n'
    'msgstr ""\n'
    '"Une traduction que Babel a repliée sur deux lignes, avec son {0} : elle ne "\n'
    '"doit pas bouger."\n'
    "\n"
    "#: app/c.py:3\n"
    'msgid "First empty"\n'
    'msgstr ""\n'
    "\n"
    "#: app/d.py:4\n"
    'msgctxt "Gym"\n'
    'msgid "Second empty"\n'
    'msgstr ""\n'
    "\n"
    "#: app/e.py:5\n"
    'msgid ""\n'
    '"A message whose msgid Babel wrapped over two lines, because it is longer than the "\n'
    '"width of the file"\n'
    'msgstr ""\n'
    "\n"
    "#: app/f.py:6\n"
    'msgid "One file"\n'
    'msgid_plural "{0} files"\n'
    'msgstr[0] ""\n'
    'msgstr[1] ""\n'
    "\n"
    "#. Label of a Data field\n"
    "#: app/g.json:7\n"
    'msgid "Done"\n'
    'msgstr "Fait"\n'
    "\n"
    '#~ msgid "Gone"\n'
    '#~ msgstr "Parti"\n'
)


class TestTheFileIsFilledInPlace(unittest.TestCase):
    """The answers go into the text of the file; nothing else moves (#1953).

    The robot used to read the catalogue with polib and save it back: polib re-wraps every long msgstr at 78
    columns, so a night that filled a few entries rewrote thousands of lines (6 420 of one fr.po), and a branch
    that had edited the same entries in the old form then merged into entries written twice and two translations
    glued in one msgstr (133 and 56 in one app).
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "fr.po"

    def _write(self, text):
        self.path.write_bytes(text.encode("utf-8"))

    def _text(self):
        return self.path.read_bytes().decode("utf-8")

    def _run(self, answers=None):
        """(exit code, output, msgids the model was asked for) of one `main()` on the file; the model answers
        `FR <msgid>` unless `answers` ({msgid: translation}) says otherwise."""
        asked = []

        def model(command, **kwargs):
            prompt = command[command.index("-p") + 1]
            items = json.loads(prompt.split("Translate these items:\n", 1)[1])
            asked.extend(item["s"] for item in items)
            reply = [{"i": it["i"], "t": (answers or {}).get(it["s"], "FR " + it["s"])} for it in items]
            return _cli(stdout=json.dumps({"is_error": False, "result": json.dumps(reply, ensure_ascii=False)}))

        out = io.StringIO()
        argv = ["translate_po.py", str(self.path), "--locale", "fr"]
        with patch.object(sys, "argv", argv), patch.object(translate_po.subprocess, "run", side_effect=model):
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                code = translate_po.main()
        return code, out.getvalue(), asked

    def _changed_lines(self, before, after):
        """[(old line, new line)] of the lines that differ, the two texts having as many lines."""
        old, new = before.split("\n"), after.split("\n")
        self.assertEqual(len(old), len(new), "the number of lines changed")
        return [(a, b) for a, b in zip(old, new) if a != b]

    def test_only_the_empty_msgstr_lines_change_and_everything_else_is_byte_identical(self):
        self._write(IN_PLACE_PO)
        code, output, asked = self._run()
        self.assertEqual(code, 0, output)
        after = self._text()
        self.assertEqual(
            self._changed_lines(IN_PLACE_PO, after),
            [
                ('msgstr ""', 'msgstr "FR First empty"'),
                ('msgstr ""', 'msgstr "FR Second empty"'),
                (
                    'msgstr ""',
                    'msgstr "FR A message whose msgid Babel wrapped over two lines, because it is longer than the '
                    'width of the file"',
                ),
            ],
        )
        # the long one-line msgstr (polib wraps it) and the wrapped one (polib rewrites it) are as they were
        self.assertIn(f'msgstr "{LONG_TRANSLATION}"\n', after)
        self.assertIn('"Une traduction que Babel a repliée sur deux lignes, avec son {0} : elle ne "\n', after)
        self.assertIn('#~ msgid "Gone"\n', after)
        self.assertEqual(sorted(asked), sorted([
            "First empty", "Second empty",
            "A message whose msgid Babel wrapped over two lines, because it is longer than the width of the file",
        ]), "the plural entry is not asked for: there is nowhere to write it")

    def test_the_old_way_rewrote_the_file(self):
        """Why the fix: the same file, read and saved by polib, no longer has the lines it had."""
        self._write(IN_PLACE_PO)
        saved = Path(self._tmp.name) / "saved.po"
        polib.pofile(str(self.path)).save(str(saved))
        self.assertNotIn(f'msgstr "{LONG_TRANSLATION}"\n', saved.read_text(encoding="utf-8"))

    def test_the_result_is_read_back_by_polib_with_each_answer_on_its_entry(self):
        self._write(IN_PLACE_PO)
        self._run()
        entries = {(e.msgid, e.msgctxt): e for e in polib.pofile(str(self.path))}
        self.assertEqual(entries[("First empty", None)].msgstr, "FR First empty")
        self.assertEqual(entries[("Second empty", "Gym")].msgstr, "FR Second empty")
        self.assertEqual(entries[("Done", None)].msgstr, "Fait")
        plural = entries[("One file", None)]
        self.assertEqual(plural.msgstr_plural, {0: "", 1: ""})

    def _all_filled(self):
        """IN_PLACE_PO with its three empty entries translated, so that nothing is left to ask for."""
        text = IN_PLACE_PO
        for old, new in (
            ('msgid "First empty"\nmsgstr ""', 'msgid "First empty"\nmsgstr "Premier"'),
            ('msgid "Second empty"\nmsgstr ""', 'msgid "Second empty"\nmsgstr "Second"'),
            ('"width of the file"\nmsgstr ""', '"width of the file"\nmsgstr "Long"'),
        ):
            self.assertEqual(text.count(old), 1, old)
            text = text.replace(old, new)
        return text

    def test_nothing_to_translate_leaves_the_file_as_it_is(self):
        done = self._all_filled()
        self._write(done)
        before_stat = self.path.stat()
        code, output, asked = self._run()
        self.assertEqual(code, 0, output)
        self.assertEqual(asked, [])
        self.assertEqual(self._text(), done)
        self.assertEqual(self.path.stat().st_mtime_ns, before_stat.st_mtime_ns, "the file was written for nothing")

    def test_an_empty_language_header_is_given_and_nothing_else_moves(self):
        empty = IN_PLACE_PO.replace('"Language: fr\\n"', '"Language: \\n"')
        self._write(empty)
        self._run()
        after = self._text()
        changed = self._changed_lines(empty, after)
        self.assertIn(('"Language: \\n"', '"Language: fr\\n"'), changed)
        self.assertEqual(len(changed), 4, changed)  # the header and the three filled entries
        self.assertEqual(polib.pofile(str(self.path)).metadata["Language"], "fr")

    def test_a_header_with_no_language_line_gets_one_and_nothing_else_moves(self):
        without = IN_PLACE_PO.replace('"Language: fr\\n"\n', "")
        self._write(without)
        self._run()
        after = self._text()
        self.assertEqual(len(after.split("\n")), len(without.split("\n")) + 1)
        self.assertEqual(polib.pofile(str(self.path)).metadata["Language"], "fr")
        self.assertIn(f'msgstr "{LONG_TRANSLATION}"\n', after)

    def test_only_the_header_to_fix_and_nothing_to_translate_still_writes_the_header(self):
        done = self._all_filled().replace('"Language: fr\\n"', '"Language: \\n"')
        self._write(done)
        code, output, asked = self._run()
        self.assertEqual(code, 0, output)
        self.assertEqual(asked, [])
        self.assertEqual(self._changed_lines(done, self._text()), [('"Language: \\n"', '"Language: fr\\n"')])

    def test_a_quote_a_backslash_and_accents_are_escaped_as_the_file_format_wants(self):
        self._write(IN_PLACE_PO)
        word = 'Dites « bonjour » : "ok" \\ fini'
        # the model's plain spaces are typeset on the way in (#3680): U+00A0 after « and before » and :
        typeset = 'Dites « bonjour » : "ok" \\ fini'
        code, output, _ = self._run({"First empty": word})
        self.assertEqual(code, 0, output)
        self.assertIn('msgstr "Dites « bonjour » : \\"ok\\" \\\\ fini"', self._text())
        first = {e.msgid: e.msgstr for e in polib.pofile(str(self.path))}["First empty"]
        self.assertEqual(first, typeset)

    def test_line_endings_are_kept(self):
        crlf = IN_PLACE_PO.replace("\n", "\r\n")
        self.path.write_bytes(crlf.encode("utf-8"))
        code, output, _ = self._run()
        self.assertEqual(code, 0, output)
        raw = self.path.read_bytes().decode("utf-8")
        self.assertEqual(raw.count("\r\n"), raw.count("\n"), "a line lost its CR")
        self.assertIn('msgstr "FR First empty"\r\n', raw)

    def test_an_entry_written_twice_is_filled_in_both_places_and_nothing_else_is_added(self):
        twice = IN_PLACE_PO + '\n#: app/h.py:8\nmsgid "First empty"\nmsgstr ""\n'
        self._write(twice)
        code, output, _ = self._run()
        self.assertEqual(code, 0, output)
        after = self._text()
        self.assertEqual(after.count('msgstr "FR First empty"'), 2)
        self.assertEqual(len(after.split("\n")), len(twice.split("\n")))

    def test_a_write_that_the_reread_cannot_vouch_for_is_refused_and_fails_the_night(self):
        """If the text edit ever moved something else, nothing is written: the file stays as it was."""
        self._write(IN_PLACE_PO)
        real = translate_po._filled_lines

        def clumsy(lines, answers, language):
            new, filled, fixed = real(lines, answers, language)
            return [line.replace('msgstr "Fait"', 'msgstr "Terminé"') for line in new], filled, fixed

        with patch.object(translate_po, "_filled_lines", clumsy):
            code, output, _ = self._run()
        self.assertEqual(code, 1, output)
        self.assertIn("NOT WRITTEN", output)
        self.assertEqual(self._text(), IN_PLACE_PO)

    def test_a_write_that_loses_an_entry_is_refused(self):
        self._write(IN_PLACE_PO)
        real = translate_po._filled_lines

        def losing(lines, answers, language):
            new, filled, fixed = real(lines, answers, language)
            dropped = ("app/g.json", 'msgid "Done"', 'msgstr "Fait"')
            return [line for line in new if not any(word in line for word in dropped)], filled, fixed

        with patch.object(translate_po, "_filled_lines", losing):
            code, output, _ = self._run()
        self.assertEqual(code, 1, output)
        self.assertEqual(self._text(), IN_PLACE_PO)

    def test_a_limit_met_halfway_writes_what_was_filled_in_place_too(self):
        self._write(IN_PLACE_PO)
        replies = [_ok_cli([(0, "Premier")]), _limit_cli()]
        out = io.StringIO()
        argv = ["translate_po.py", str(self.path), "--locale", "fr", "--batch", "1"]
        with patch.object(sys, "argv", argv), patch.object(
            translate_po.subprocess, "run", side_effect=lambda *a, **k: replies.pop(0)
        ), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = translate_po.main()
        self.assertEqual(code, 1, out.getvalue())
        after = self._text()
        self.assertEqual(len(self._changed_lines(IN_PLACE_PO, after)), 1)
        self.assertIn(f'msgstr "{LONG_TRANSLATION}"\n', after)


NBSP = " "


class TestTheNightTypesetsFrench(unittest.TestCase):
    """French sets a NON-BREAKING space before « ? ! : ; » » and after « « »; the model writes plain ones, and a plain
    space lets the browser leave the sign alone at the start of a line (the Finance welcome, 2.12.2026; #3680)."""

    ANSWER = "Voulez-vous continuer ? Oui : « Non » ; {0} !"
    TYPESET = f"Voulez-vous continuer{NBSP}? Oui{NBSP}: «{NBSP}Non{NBSP}»{NBSP}; {{0}}{NBSP}!"

    def _batch(self, lang):
        with patch.object(translate_po, "_claude", return_value=_answer([(0, self.ANSWER)])):
            return translate_po.translate_batch(["Do you want to continue? {0}"], lang, "sonnet")

    def test_a_french_answer_is_typeset_before_it_is_written(self):
        self.assertEqual(self._batch("fr"), {0: self.TYPESET})

    def test_a_swiss_french_catalogue_is_typeset_too(self):
        self.assertEqual(self._batch("fr_CH"), {0: self.TYPESET})

    def test_another_language_keeps_its_own_spaces(self):
        self.assertEqual(self._batch("de"), {0: self.ANSWER})

    def test_the_night_writes_the_non_breaking_space_into_the_file(self):
        with tempfile.TemporaryDirectory() as directory:
            po = _po(Path(directory) / "fr.po", [("Continue?", "")])
            answer = _answer([(0, "Continuer ?")])
            argv = ["translate_po.py", str(po), "--locale", "fr"]
            reply = _cli(stdout=json.dumps({"is_error": False, "result": answer}))
            out = io.StringIO()
            with patch.object(sys, "argv", argv), patch.object(translate_po.subprocess, "run", return_value=reply):
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    code = translate_po.main()
            self.assertEqual(code, 0, out.getvalue())
            self.assertIn(f'msgstr "Continuer{NBSP}?"', po.read_text(encoding="utf-8"))
            self.assertNotIn('msgstr "Continuer ?"', po.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
