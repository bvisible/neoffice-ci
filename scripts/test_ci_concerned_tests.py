"""The choice of the tests a change concerns: what is picked and why, since when, and what it must never miss."""

import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import ci_concerned_tests as concerned  # noqa: E402

FILES = {
    "shop/__init__.py": "",
    "shop/hooks.py": "doc_events = {}\n",
    "shop/price.py": "def net_price(amount):\n    return amount\n\n\ndef other(amount):\n    return amount + 1\n",
    "shop/cart.py": "from shop.price import net_price\n\n\ndef cart_total(lines):\n    return sum(net_price(x) for x in lines)\n",
    "shop/public/js/till.js": "const a = 1;\n",
    "shop/shop/doctype/gift_card/gift_card.py": "class GiftCard:\n    def validate(self):\n        pass\n",
    "shop/shop/doctype/gift_card/test_gift_card.py": "import frappe\nfrappe.db\n\nclass T:\n    def test_card(self):\n        pass\n",
    "shop/tests/__init__.py": "",
    "shop/tests/test_price.py": "from shop.price import net_price\nimport frappe\nfrappe.db\n\nclass T:\n    def test_net(self):\n        net_price(1)\n",
    "shop/tests/test_cart.py": "from shop import cart\nimport frappe\nfrappe.db\n\nclass T:\n    def test_total(self):\n        cart.cart_total([1])\n",
    "shop/tests/test_till_script.py": 'TILL = "till.js"\n\nclass T:\n    def test_reads(self):\n        pass\n',
    "shop/tests/test_every_script.py": 'import os\nfor x in os.walk("."):\n    x == ".js"\n\nclass T:\n    def test_all(self):\n        pass\n',
    "shop/tests/test_unrelated.py": "import frappe\nfrappe.db\n\nclass T:\n    def test_nothing(self):\n        pass\n",
}


class Repository:
    def __init__(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = self.folder.name
        self.git("init", "-q")
        self.commit(FILES)

    def git(self, *args):
        done = subprocess.run(
            ["git", "-C", self.root, "-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false", *args],
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.strip()

    def commit(self, files):
        for path, text in files.items():
            target = pathlib.Path(self.root, path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")
        return self.git("rev-parse", "HEAD")

    def picked(self, *more):
        out = os.path.join(self.root, ".git", "picked.json")
        subprocess.run(
            [sys.executable, str(HERE / "ci_concerned_tests.py"), "choose", "--root", self.root, "--app", "shop"]
            + ["--head", "HEAD", "--out", out, *more],
            check=True,
            capture_output=True,
            env={**os.environ, "GITHUB_TOKEN": ""},
        )
        with open(out) as handle:
            return json.load(handle)


class WhatIsPicked(unittest.TestCase):
    def setUp(self):
        self.repository = Repository()
        self.addCleanup(self.repository.folder.cleanup)

    def names(self, change):
        self.repository.commit(change)
        return {os.path.basename(f) for f in self.repository.picked("--base", "HEAD^")["files"]}

    def test_a_changed_function_brings_its_test_and_the_test_of_who_calls_it(self):
        names = self.names({"shop/price.py": FILES["shop/price.py"].replace("return amount\n", "return amount * 2\n", 1)})
        self.assertLessEqual({"test_price.py", "test_cart.py"}, names)
        self.assertNotIn("test_unrelated.py", names)

    def test_a_changed_doctype_brings_its_own_test(self):
        path = "shop/shop/doctype/gift_card/gift_card.py"
        self.assertIn("test_gift_card.py", self.names({path: FILES[path].replace("pass", "return 1")}))

    def test_a_script_brings_the_test_that_names_it_and_the_guard_on_every_script(self):
        names = self.names({"shop/public/js/till.js": "const a = 2;\n"})
        self.assertEqual(names, {"test_till_script.py", "test_every_script.py"})

    def test_a_changed_test_is_played(self):
        path = "shop/tests/test_unrelated.py"
        self.assertIn("test_unrelated.py", self.names({path: FILES[path] + "\n\nX = 1\n"}))

    def test_a_deleted_file_is_read_as_it_was(self):
        os.remove(os.path.join(self.repository.root, "shop/price.py"))
        self.assertLessEqual({"test_price.py", "test_cart.py"}, self.names({"shop/hooks.py": "doc_events = {}\n"}))

    def test_a_word_of_a_document_concerns_nobody(self):
        self.assertEqual(self.names({"README.md": "net_price is a price\n"}), set())

    def test_the_words_of_a_built_file_concern_nobody(self):
        """Its build carries every library: a bundle of the till had 19 test files played for words like « ERROR »."""
        words = "cart_total test_total shop cart "
        # the same words written by somebody, in a file whose name has eight letters where a build puts its fingerprint
        self.assertIn("test_cart.py", self.names({"shop/public/css/till-planning.css": words + "\n"}))
        for path, text in {
            "shop/public/pos/assets/cart-A1b2_C3d.css": words + "\n",  # a fingerprint in its name
            "shop/public/pos/worker.html": words * 30 + "\n",  # a line no one writes
        }.items():
            with self.subTest(path=path):
                self.assertNotIn("test_cart.py", self.names({path: text}))

    def test_the_budget_bounds_the_run_but_not_what_changed_itself(self):
        many = {f"shop/tests/test_more_{i}.py": FILES["shop/tests/test_price.py"] for i in range(30)}
        self.repository.commit(many)
        self.repository.commit({"shop/price.py": FILES["shop/price.py"].replace("return amount\n", "return 0\n", 1)})
        self.assertEqual(len(self.repository.picked("--base", "HEAD^", "--budget", "5")["files"]), 10)
        self.repository.commit({path: text + "\n\nX = 1\n" for path, text in many.items()})
        self.assertGreaterEqual(len(self.repository.picked("--base", "HEAD^", "--budget", "5")["files"]), 30)


class SinceWhen(unittest.TestCase):
    """The range starts where a run last gave a verdict: no push falls between two runs."""

    def setUp(self):
        self.calls = []

    def github(self, runs, jobs=None, logs=None):
        def answer(path):
            self.calls.append(path)
            return {"jobs": (jobs or {})[int(path.split("/runs/")[1].split("/")[0])]} if "/jobs" in path else {"workflow_runs": runs}

        answer.raw = lambda path: (logs or {})[int(path.split("/jobs/")[1].split("/")[0])]
        return answer

    @staticmethod
    def run_of(number, conclusion):
        return {"id": number, "head_sha": f"sha{number}", "conclusion": conclusion, "created_at": f"2026-12-24T10:{number:02d}:00Z"}

    @staticmethod
    def job(number, played, javascript="success"):
        return {
            "id": number,
            "name": "ci / build + tests (shop)",
            "conclusion": "failure",
            "steps": [
                {"name": concerned.PLAYED, "conclusion": played},
                {"name": "JavaScript tests", "conclusion": javascript},
            ],
        }

    def test_a_replaced_run_is_no_verdict(self):
        github = self.github([self.run_of(1, "success"), self.run_of(2, "cancelled"), self.run_of(3, "cancelled")])
        self.assertEqual(concerned.last_verdict(github, "o/r", "w.yml", "main"), ("sha1", []))

    def test_a_red_run_gives_its_red_tests_to_the_next(self):
        log = (
            "2026-12-24T10:00:00Z ERROR: setUpClass (shop.tests.test_price.T)\n"
            "2026-12-24T10:00:00Z FAIL: test_x (shop.tests.test_cart.T.test_x)\n"
            "2026-12-24T10:00:00Z FAILED ../apps/shop/shop/tests/test_unrelated.py::test_y - AssertionError\n"
        )
        github = self.github([self.run_of(1, "success"), self.run_of(2, "failure")], {2: [self.job(7, "failure")]}, {7: log})
        red = ["shop/tests/test_cart.py", "shop/tests/test_price.py", "shop/tests/test_unrelated.py"]
        self.assertEqual(concerned.last_verdict(github, "o/r", "w.yml", "main"), ("sha2", red))

    def test_a_run_cut_before_its_tests_or_in_the_middle_is_no_verdict(self):
        github = self.github(
            [self.run_of(1, "success"), self.run_of(2, "failure"), self.run_of(3, "failure")],
            {2: [self.job(7, "failure")], 3: [self.job(8, "skipped")]},
            {7: "the runner was lost\n"},
        )
        self.assertEqual(concerned.last_verdict(github, "o/r", "w.yml", "main"), ("sha1", []))

    def test_red_javascript_alone_is_a_verdict(self):
        github = self.github([self.run_of(2, "failure")], {2: [self.job(7, "success", "failure")]}, {7: "not ok 1 - x\n"})
        self.assertEqual(concerned.last_verdict(github, "o/r", "w.yml", "main"), ("sha2", []))

    def pytest_beside(self, played, log):
        """The run of an app whose `pytest` step is red, after the tests of the frappe runner."""
        job = self.job(7, played)
        job["steps"].insert(1, {"name": f"{concerned.PYTEST} (blocking)", "conclusion": "failure"})
        return self.github([self.run_of(1, "success"), self.run_of(2, "failure")], {2: [job]}, {7: log})

    def test_a_pytest_cut_at_its_ceiling_is_no_verdict(self):
        """nora, 24.12: cut at 900 s, half played. The next push judged one file, and nobody the eleven of the cut run."""
        cut = "................ [ 50%]\n::error title=pytest ceiling::pytest shop/tests stopped at its ceiling of 900 s (exit 124)\n"
        for played, before in (("success", ""), ("failure", "FAIL: test_x (shop.tests.test_cart.T.test_x)\n")):
            with self.subTest(played=played):
                github = self.pytest_beside(played, before + cut)
                self.assertEqual(concerned.last_verdict(github, "o/r", "w.yml", "main"), ("sha1", []))

    def test_the_red_tests_of_pytest_are_given_to_the_next_run(self):
        # the script of the step is in the log too, and it writes the same sentence with a variable in it
        log = 'msg="stopped at its ceiling of ${ceiling} s"\nFAILED ../apps/shop/shop/tests/test_cart.py::test_y - AssertionError\n'
        github = self.pytest_beside("success", log)
        self.assertEqual(concerned.last_verdict(github, "o/r", "w.yml", "main"), ("sha2", ["shop/tests/test_cart.py"]))

    def test_a_guard_that_stays_red_beside_green_tests_does_not_take_the_verdict_away(self):
        github = self.github([self.run_of(1, "success"), self.run_of(2, "failure")], {2: [self.job(7, "success")]})
        self.assertEqual(concerned.last_verdict(github, "o/r", "w.yml", "main"), ("sha2", []))

    def test_nor_when_no_test_was_concerned(self):
        def jobs(chosen="success", light="skipped"):
            return [
                {"name": "ci / gate (shop)", "conclusion": chosen, "steps": [{"name": concerned.CHOSEN, "conclusion": chosen}]},
                {"name": "ci / build + tests (shop)", "conclusion": "skipped", "steps": []},
                {"name": "ci / documentation and translations only — light check (shop)", "conclusion": light, "steps": []},
                {"name": "ci / a guard (shop)", "conclusion": "failure", "steps": []},
            ]

        for given, expected in ((jobs(), "sha2"), (jobs(light="failure"), "sha1"), (jobs(chosen="failure"), "sha1")):
            with self.subTest(expected=expected):
                github = self.github([self.run_of(1, "success"), self.run_of(2, "failure")], {2: given})
                self.assertEqual(concerned.last_verdict(github, "o/r", "w.yml", "main"), (expected, []))

    def test_no_verdict_at_all_starts_from_the_push(self):
        repository = Repository()
        self.addCleanup(repository.folder.cleanup)
        first = repository.git("rev-parse", "HEAD")
        repository.commit({"shop/price.py": "def net_price(amount):\n    return 3\n"})
        repository.commit({"README.md": "x\n"})
        self.assertIn("shop/tests/test_price.py", repository.picked("--before", first)["files"])
        # A forced push: its parent is nowhere, the last commit alone is judged.
        self.assertEqual(repository.picked("--before", "0" * 40)["changed"], ["README.md"])

    def test_the_red_tests_are_played_again_whatever_changed(self):
        repository = Repository()
        self.addCleanup(repository.folder.cleanup)
        app = concerned.App(repository.root, "shop")
        ranked = concerned.rank(app, [concerned.Change("README.md")], None, ["shop/tests/test_unrelated.py", "shop/tests/test_gone.py"])
        self.assertEqual(concerned.pick(app, ranked, 1), ["shop/tests/test_unrelated.py"])


class WhatPytestIsNeverGiven(unittest.TestCase):
    """pytest reads `collect_ignore` when it walks through a folder, not for a file it is given by name: two scripts of an app
    were picked, could not pass, and as the red of each verdict they were played again by every run (25.12.2026)."""

    SCRIPT = "from shop.price import net_price\n\n\ndef test_prices(results):\n    net_price(1)\n"
    CHANGE = {"shop/price.py": "def net_price(amount):\n    return amount * 2\n"}

    def setUp(self):
        self.repository = Repository()
        self.addCleanup(self.repository.folder.cleanup)

    def lay(self, conftest, **files):
        self.repository.commit({"shop/tests/conftest.py": conftest, **{f"shop/tests/{name}": text for name, text in files.items()}})

    def test_a_script_its_conftest_keeps_out_is_never_picked(self):
        self.lay('import os\n\ncollect_ignore = [\n    "test_bench_script.py",\n    "old",\n]\n', **{"test_bench_script.py": self.SCRIPT})
        self.repository.commit({"shop/tests/old/test_old.py": self.SCRIPT})
        self.repository.commit({**self.CHANGE, "shop/tests/test_bench_script.py": self.SCRIPT + "\n\nX = 1\n"})
        files = self.repository.picked("--base", "HEAD^^")["files"]
        self.assertIn("shop/tests/test_price.py", files)
        self.assertNotIn("shop/tests/test_bench_script.py", files)
        self.assertNotIn("shop/tests/old/test_old.py", files, "a folder is kept out with what it holds")

    def test_nor_when_it_was_red_at_the_last_verdict(self):
        self.lay('collect_ignore = ["test_bench_script.py"]\n', **{"test_bench_script.py": self.SCRIPT})
        app = concerned.App(self.repository.root, "shop")
        red = ["shop/tests/test_bench_script.py", "shop/tests/test_unrelated.py"]
        ranked = concerned.rank(app, [concerned.Change("README.md")], None, red)
        self.assertEqual(concerned.pick(app, ranked, 1), ["shop/tests/test_unrelated.py"])

    def test_one_the_runner_of_the_bench_plays_is_still_picked(self):
        """The bench collects the classes of unittest and reads no conftest."""
        text = "import unittest\nfrom shop.price import net_price\n\n\nclass T(unittest.TestCase):\n    def test_it(self):\n        net_price(1)\n"
        self.lay('collect_ignore = ["test_bench_class.py"]\n', **{"test_bench_class.py": text})
        self.repository.commit(self.CHANGE)
        self.assertIn("shop/tests/test_bench_class.py", self.repository.picked("--base", "HEAD^")["files"])

    def test_a_list_built_by_code_is_not_read_and_stops_nothing(self):
        self.lay('collect_ignore = [name for name in ("test_bench_script.py",)]\n', **{"test_bench_script.py": self.SCRIPT})
        self.repository.commit(self.CHANGE)
        self.assertIn("shop/tests/test_bench_script.py", self.repository.picked("--base", "HEAD^")["files"])


class TheStepsItReadsAreThoseOfTheWorkflow(unittest.TestCase):
    def test_both_test_jobs_carry_them(self):
        text = (HERE.parent / ".github" / "workflows" / "frappe-app-ci.yml").read_text(encoding="utf-8")
        self.assertEqual(text.count(f"      - name: {concerned.PLAYED}\n"), 2)
        self.assertEqual(text.count(f"      - name: {concerned.PYTEST} ("), 2)
        self.assertEqual(len(re.findall(r"stopped at its ceiling of \$\{ceiling\} s", text)), 2)
        self.assertEqual(text.count(f"      - name: {concerned.CHOSEN}\n"), 1)
        self.assertEqual(len(re.findall(rf"(?m)^    name: {re.escape(concerned.TESTS_JOB)} \(", text)), 2)
        self.assertEqual(len(re.findall(rf"(?m)^    name: .*{re.escape(concerned.LIGHT_JOB)} \(", text)), 1)


if __name__ == "__main__":
    unittest.main()
