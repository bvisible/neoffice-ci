#!/usr/bin/env python3
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_site_keys as keys  # noqa: E402

SCRIPT = Path(__file__).with_name("check_site_keys.py")
DAY = "2026-12-17"
WHY = "what the key is for, in a sentence"


def declared(key, kind="secret", **more):
    entry = {"key": key, "kind": kind, "why": WHY, "inherited_on": DAY}
    if kind == "feature":
        entry["until"] = "the removal of the keys"
    entry.update(more)
    return entry


def accepted(key, kind="secret", **more):
    entry = {"key": key, "kind": kind, "why": WHY, "accepted_by": "Alice (rule N4)", "accepted_on": "2026-12-20"}
    entry.update(more)
    return entry


class Repository(unittest.TestCase):
    def repo(self, files, config=None):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, folder, True)
        for name, source in files.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(source), encoding="utf-8")
        base = {"owners": ["Alice", "Bob"], "stock_day": DAY, "keys": []}
        base.update(config or {})
        (folder / keys.CONFIG).write_text(json.dumps(base), encoding="utf-8")
        return folder

    def judged(self, files, config=None):
        folder = self.repo(files, config)
        return keys.judge(folder, json.loads((folder / keys.CONFIG).read_text(encoding="utf-8")))

    def refused_keys(self, files, config=None):
        return [line for line in self.judged(files, config) if "reads the site key" in line]


class Reading(Repository):
    """Every way the code has to read the site's configuration is seen."""

    def test_the_forms_of_a_read_are_all_seen(self):
        for read in (
            'frappe.conf.get("app_new")',
            'frappe.conf["app_new"]',
            "frappe.conf.app_new",
            '"app_new" in frappe.conf',
            'getattr(frappe.conf, "app_new", None)',
            'frappe.local.conf.get("app_new")',
            'frappe.get_site_config().get("app_new")',
            'frappe.get_conf().get("app_new")',
            'frappe.utils.cint(frappe.conf.get("app_new"))',
            '(frappe.conf or {}).get("app_new")',
        ):
            with self.subTest(read=read):
                refused = self.refused_keys({"app/a.py": f"import frappe\n\ndef f():\n    return {read}\n"})
                self.assertEqual(len(refused), 1, refused)
                self.assertIn("`app_new`", refused[0])
                self.assertIn("app/a.py:4", refused[0])

    def test_a_name_that_holds_the_configuration_is_followed(self):
        refused = self.refused_keys(
            {
                "app/a.py": """
                import frappe
                from frappe import conf as site

                def f():
                    settings = frappe.local.conf
                    again = settings
                    return settings.get("app_one"), again.get("app_two"), site.get("app_three")
                """
            }
        )
        self.assertEqual(len(refused), 3, refused)

    def test_the_loop_over_flags_and_configuration_is_followed(self):
        refused = self.refused_keys(
            {
                "app/a.py": """
                import frappe

                def f():
                    for source in (frappe.flags, frappe.conf):
                        if source.get("app_arm") is not None:
                            return source.get("app_arm")
                """
            }
        )
        self.assertEqual(len(refused), 1, refused)

    def test_a_key_held_in_a_constant_is_read_as_its_string(self):
        refused = self.refused_keys(
            {
                "app/a.py": 'KEY = "app_held"\n\ndef f():\n    import frappe\n\n    return frappe.conf.get(KEY)\n',
                "app/b.py": "import frappe\nfrom app.a import KEY as OTHER\n\nx = frappe.conf.get(OTHER)\n",
                "app/c.py": "import frappe\nfrom app import a\n\nx = frappe.conf.get(a.KEY)\n",
            }
        )
        self.assertEqual(len(refused), 1, refused)
        self.assertIn("2 more read(s)", refused[0])

    def test_a_loop_over_a_tuple_of_keys_reads_each_of_them(self):
        refused = self.refused_keys(
            {
                "app/a.py": """
                import frappe

                def f():
                    return {name: frappe.conf.get(name) for name in ("app_one", "app_two")}
                """
            }
        )
        self.assertEqual(len(refused), 2, refused)

    def test_a_name_is_what_its_own_function_made_it(self):
        refused = self.judged(
            {
                "app/a.py": """
                import frappe
                KEY = "app_module"

                def one():
                    key = "app_one"
                    conf = frappe.local.conf
                    return conf.get(key)

                def two(key):
                    conf = {"app_not_the_site": 1}
                    return conf.get("app_not_the_site"), frappe.conf.get(key)

                def three():
                    key = "app_three"
                    return key

                def four(KEY):
                    return frappe.conf.get(KEY)
                """
            }
        )
        read = [line for line in refused if "reads the site key" in line]
        self.assertEqual(len(read), 1, refused)
        self.assertIn("`app_one`", read[0])
        unseen = [line for line in refused if "cannot see" in line]
        self.assertEqual(len(unseen), 2, refused)

    def test_what_is_not_the_configuration_is_not_read(self):
        self.assertEqual(
            self.judged(
                {
                    "app/a.py": """
                    import frappe

                    def f(settings, cache):
                        frappe.flags.get("app_flag")
                        settings.get("app_setting")
                        cache["app_cached"]
                        frappe.conf.update({"app_written": 1})
                        frappe.conf.pop("app_removed", None)
                        return frappe.db.get_single_value("App Settings", "app_ticked")
                    """
                }
            ),
            [],
        )

    def test_tests_and_ignored_paths_are_not_read(self):
        read = 'import frappe\nx = frappe.conf.get("app_new")\n'
        files = {
            "app/tests/test_a.py": read,
            "app/test_b.py": read,
            "app/conftest.py": read,
            "app/scripts/bench_a.py": read,
            "app/public/node_modules/x.py": read,
        }
        ignore = [{"path": "app/scripts/*", "why": "benches run by hand, never by a client"}]
        self.assertEqual(self.judged(files, {"ignore": ignore}), [])

    def test_a_ignored_path_with_no_reason_is_refused(self):
        self.assertTrue(self.judged({"app/a.py": "x = 1\n"}, {"ignore": [{"path": "app/scripts/*", "why": "no"}]}))

    def test_a_file_that_does_not_parse_does_not_stop_the_others(self):
        refused = self.refused_keys(
            {"app/broken.py": "def (:\n", "app/a.py": 'import frappe\nx = frappe.conf.get("app_new")\n'}
        )
        self.assertEqual(len(refused), 1, refused)


class Declaring(Repository):
    READ = 'import frappe\nx = frappe.conf.get("app_new")\n'

    def test_a_declared_key_passes(self):
        self.assertEqual(self.judged({"app/a.py": self.READ}, {"keys": [declared("app_new")]}), [])
        self.assertEqual(self.judged({"app/a.py": self.READ}, {"keys": [accepted("app_new")]}), [])

    def test_a_key_that_is_read_and_not_declared_is_refused_with_the_rule(self):
        folder = self.repo({"app/a.py": self.READ})
        run = subprocess.run([sys.executable, str(SCRIPT), "--root", str(folder)], capture_output=True, text=True)
        self.assertEqual(run.returncode, 1, run.stdout)
        self.assertIn("app/a.py:2 reads the site key `app_new`", run.stdout)
        self.assertIn("rule N4", run.stdout)

    def test_a_declaration_that_nothing_reads_is_refused(self):
        refused = self.judged({"app/a.py": "x = 1\n"}, {"keys": [declared("app_gone")]})
        self.assertEqual(len(refused), 1)
        self.assertIn("read nowhere", refused[0])

    def test_a_key_declared_twice_is_refused(self):
        refused = self.judged({"app/a.py": self.READ}, {"keys": [declared("app_new"), declared("app_new")]})
        self.assertTrue(any("twice" in line for line in refused), refused)

    def flaws(self, entry):
        return self.judged({"app/a.py": self.READ}, {"keys": [entry]})

    def test_an_unknown_kind_is_refused(self):
        self.assertTrue(any("unknown" in line for line in self.flaws(declared("app_new", kind="toggle"))))

    def test_a_reason_that_says_nothing_is_refused(self):
        self.assertTrue(any("why" in line for line in self.flaws(declared("app_new", why="a key"))))

    def test_a_standing_is_one_of_two(self):
        none = {"key": "app_new", "kind": "secret", "why": WHY}
        both = declared("app_new", accepted_by="Alice", accepted_on="2026-12-20")
        self.assertTrue(any("either" in line for line in self.flaws(none)))
        self.assertTrue(any("either" in line for line in self.flaws(both)))

    def test_a_key_is_accepted_by_an_owner_not_by_a_session(self):
        refused = self.flaws(accepted("app_new", accepted_by="the session that wrote it"))
        self.assertTrue(any("not a session" in line for line in refused), refused)
        self.assertEqual(self.flaws(accepted("app_new", accepted_by="bob")), [])

    def test_an_acceptance_has_a_day(self):
        self.assertTrue(any("accepted_on" in line for line in self.flaws(accepted("app_new", accepted_on=""))))

    def test_a_feature_key_is_never_accepted(self):
        refused = self.flaws(accepted("app_new", kind="feature"))
        self.assertTrue(any("never accepted" in line for line in refused), refused)

    def test_an_inherited_feature_key_says_what_removes_it(self):
        self.assertEqual(self.flaws(declared("app_new", kind="feature")), [])
        refused = self.flaws(declared("app_new", kind="feature", until=""))
        self.assertTrue(any("until" in line for line in refused), refused)

    def test_a_key_cannot_be_inherited_after_the_stock_day(self):
        refused = self.flaws(declared("app_new", inherited_on="2026-12-18"))
        self.assertTrue(any("after the stock day" in line for line in refused), refused)

    def test_the_stock_day_is_asked(self):
        folder = self.repo({"app/a.py": self.READ}, {"stock_day": ""})
        refused = keys.judge(folder, json.loads((folder / keys.CONFIG).read_text(encoding="utf-8")))
        self.assertTrue(any("stock_day" in line for line in refused), refused)

    def test_a_name_fits_its_kind(self):
        self.assertEqual(self.flaws(declared("app_new", kind="kill-switch")).__len__(), 1)
        self.assertEqual(self.flaws(declared("app_new", kind="business-app")).__len__(), 1)
        self.assertEqual(self.flaws(declared("app_new", kind="offer")).__len__(), 1)
        for key, kind in (
            ("app_new_off", "kill-switch"),
            ("app_new_disabled", "kill-switch"),
            ("disable_app_new", "kill-switch"),
            ("app_active", "business-app"),
            ("neoffice_offer", "offer"),
        ):
            with self.subTest(key=key):
                source = f'import frappe\nx = frappe.conf.get("{key}")\n'
                self.assertEqual(self.judged({"app/a.py": source}, {"keys": [accepted(key, kind=kind)]}), [])


class Hidden(Repository):
    """A key whose name the check cannot read is not a way round it."""

    HELPER = """
    import frappe

    def _on(key):
        return frappe.utils.cint(frappe.conf.get(key))
    """
    READER = {"path": "app/switch.py", "function": "_on", "why": "reads the key its caller names", "accepted_by": "Alice", "accepted_on": "2026-12-20"}

    def test_a_key_passed_to_a_helper_is_refused_until_the_helper_is_declared(self):
        refused = self.judged({"app/switch.py": self.HELPER})
        self.assertEqual(len(refused), 1)
        self.assertIn("app/switch.py:5", refused[0])
        self.assertIn("`_on`", refused[0])

    def test_a_declared_helper_sends_its_callers_keys_to_the_judgment(self):
        files = {
            "app/switch.py": self.HELPER,
            "app/use.py": 'from app.switch import _on\n\nif _on("app_new"):\n    pass\n',
            "app/other.py": 'from app import switch\n\nswitch._on("app_other")\n',
        }
        refused = self.judged(files, {"dynamic": [self.READER]})
        names = sorted(re.search(r"site key (`\w+`)", line).group(1) for line in refused if "reads the site key" in line)
        self.assertEqual(names, ["`app_new`", "`app_other`"], refused)
        both = {"dynamic": [self.READER], "keys": [declared("app_new"), declared("app_other")]}
        self.assertEqual(self.judged(files, both), [])

    def test_a_helper_is_followed_in_the_file_that_declares_it(self):
        files = {"app/switch.py": textwrap.dedent(self.HELPER) + '\n\ndef later():\n    return _on("app_same_file")\n'}
        refused = self.judged(files, {"dynamic": [self.READER]})
        self.assertEqual([re.search(r"site key (`\w+`)", line).group(1) for line in refused if "reads the site key" in line], ["`app_same_file`"], refused)

    def test_another_function_of_the_same_name_is_not_the_helper(self):
        files = {
            "app/switch.py": self.HELPER,
            "app/other.py": 'def _on(key):\n    return key\n\n_on("app_not_a_site_key")\n',
            "app/use.py": 'from app.other import _on\n\n_on("app_not_either")\n',
            "app/same.py": 'from app import switch\n\nswitch._on("app_is_one")\n',
        }
        refused = self.judged(files, {"dynamic": [self.READER]})
        names = sorted(re.search(r"site key (`\w+`)", line).group(1) for line in refused if "reads the site key" in line)
        self.assertEqual(names, ["`app_is_one`"], refused)

    def test_a_helper_whose_callers_pass_no_key_is_not_followed(self):
        files = {"app/switch.py": self.HELPER, "app/use.py": 'from app.switch import _on\n\n_on("path/to/a/file")\n'}
        self.assertEqual(self.judged(files, {"dynamic": [dict(self.READER, follow=False)]}), [])

    def test_a_helper_declared_and_no_longer_hidden_is_refused(self):
        refused = self.judged({"app/a.py": "x = 1\n"}, {"dynamic": [self.READER]})
        self.assertTrue(any("reads no unseen key" in line for line in refused), refused)

    def test_a_helper_is_accepted_by_an_owner(self):
        reader = dict(self.READER, accepted_by="a session")
        refused = self.judged({"app/switch.py": self.HELPER}, {"dynamic": [reader]})
        self.assertTrue(any("not a session" in line for line in refused), refused)


class Tables(Repository):
    """A dictionary that holds keys is a read of each of them."""

    TABLE = 'import frappe\n\nKEYED = {"tool_a": "app_a", "tool_b": "app_b"}\n\ndef on(tool):\n    return frappe.conf.get(KEYED[tool])\n'
    DECLARED = {"path": "app/t.py", "name": "KEYED", "part": "values", "why": "the site key of each tool", "inherited_on": DAY}

    def test_each_value_of_a_declared_table_is_judged(self):
        refused = self.judged({"app/t.py": self.TABLE}, {"tables": [self.DECLARED], "dynamic": [dict(self.READER, follow=False)]})
        self.assertEqual(sorted(re.search(r"site key (`\w+`)", line).group(1) for line in refused), ["`app_a`", "`app_b`"], refused)
        both = {"tables": [self.DECLARED], "dynamic": [dict(self.READER, follow=False)], "keys": [declared("app_a"), declared("app_b")]}
        self.assertEqual(self.judged({"app/t.py": self.TABLE}, both), [])

    READER = {"path": "app/t.py", "function": "on", "why": "reads the key the table gives it", "inherited_on": DAY}

    def test_a_table_can_hold_its_keys_in_its_keys(self):
        files = {"app/t.py": 'KEYED = {"app_a": 1}\n'}
        table = dict(self.DECLARED, part="keys")
        self.assertEqual(self.judged(files, {"tables": [table], "keys": [declared("app_a")]}), [])

    def test_a_table_that_is_gone_is_refused_and_an_empty_one_is_not(self):
        refused = self.judged({"app/t.py": "x = 1\n"}, {"tables": [self.DECLARED]})
        self.assertTrue(any("is not there" in line for line in refused), refused)
        self.assertEqual(self.judged({"app/t.py": "KEYED = {}\n"}, {"tables": [self.DECLARED]}), [])
        refused = self.judged({"app/t.py": self.TABLE}, {"tables": [dict(self.DECLARED, part="both")], "keys": [declared("app_a"), declared("app_b")], "dynamic": [dict(self.READER, follow=False)]})
        self.assertTrue(any("`part`" in line for line in refused), refused)

    def test_a_table_is_declared_by_an_owner_or_inherited(self):
        refused = self.judged({"app/t.py": self.TABLE}, {"tables": [dict(self.DECLARED, inherited_on="")], "keys": [declared("app_a"), declared("app_b")], "dynamic": [dict(self.READER, follow=False)]})
        self.assertTrue(any("either" in line for line in refused), refused)


class Running(Repository):
    def run_check(self, folder, *args):
        return subprocess.run([sys.executable, str(SCRIPT), "--root", str(folder), *args], capture_output=True, text=True)

    def test_a_repository_without_the_file_is_not_judged(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, folder, True)
        (folder / "a.py").write_text('import frappe\nx = frappe.conf.get("app_new")\n', encoding="utf-8")
        run = self.run_check(folder)
        self.assertEqual((run.returncode, "nothing is watched" in run.stdout), (0, True))

    def test_pre_commit_judges_only_what_it_reads(self):
        folder = self.repo({"app/a.py": 'import frappe\nx = frappe.conf.get("app_new")\n'})
        self.assertEqual(self.run_check(folder, "app/readme.md", "app/a.js").returncode, 0)
        self.assertEqual(self.run_check(folder, "app/a.py").returncode, 1)
        self.assertEqual(self.run_check(folder, keys.CONFIG).returncode, 1)

    def test_a_file_that_is_not_json_is_refused(self):
        folder = self.repo({"app/a.py": "x = 1\n"})
        (folder / keys.CONFIG).write_text("{", encoding="utf-8")
        run = self.run_check(folder)
        self.assertEqual(run.returncode, 1)
        self.assertIn("not valid JSON", run.stdout)

    def test_the_inventory_lists_what_is_read_and_refuses_nothing(self):
        folder = self.repo(
            {"app/a.py": 'import frappe\nx = frappe.conf.get("app_new")\ny = frappe.conf.get("app_api_key")\n'},
            {"keys": [declared("app_api_key")]},
        )
        run = self.run_check(folder, "--inventory")
        self.assertEqual(run.returncode, 0)
        self.assertIn("app_new [NOT DECLARED]", run.stdout)
        self.assertIn("app_api_key [inherited secret]", run.stdout)
        as_json = json.loads(self.run_check(folder, "--inventory", "--json").stdout)
        self.assertEqual([row["key"] for row in as_json["keys"]], ["app_api_key", "app_new"])


if __name__ == "__main__":
    unittest.main()
