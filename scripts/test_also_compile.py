"""The `also_compile` input of frappe-app-ci.yml: catalogues of other apps, compiled after the app's own.

An instance compiles the catalogues of every app at each update; the test jobs compiled the app's own alone, so a
test that reads frappe's words in another language read the English ones. Without the input, nothing changes.

Plays the real "Compile the app's translation catalogues" step of both test jobs, `bench` replaced by a recorder.

Run: python3 -m unittest scripts/test_also_compile.py
"""

import re
import shutil
import unittest

from test_frappe_major import DEFAULTS, WORKFLOW, Bench, expand, job, step_script

JOBS = ("tests", "tests-mini")
STEP = "Compile the app's translation catalogues"
# the step ends by dropping the cached dictionaries: every catalogue must be compiled before that
CLEAR = "bench --site test_site clear-cache"


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class TestAlsoCompile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")

    def calls(self, name, also):
        values = dict(DEFAULTS, also_compile=also)
        bench = Bench()
        self.addCleanup(bench.close)
        done = bench.play(expand(step_script(job(self.text, name), STEP), values))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return bench.recorded()

    def test_without_the_input_only_the_app_is_compiled(self):
        for name in JOBS:
            with self.subTest(job=name):
                self.assertEqual(self.calls(name, ""), ["bench compile-po-to-mo --app an_app --force", CLEAR])

    def test_the_apps_asked_are_compiled_after_it(self):
        for name in JOBS:
            with self.subTest(job=name):
                self.assertEqual(
                    self.calls(name, "frappe, erpnext"),
                    [f"bench compile-po-to-mo --app {app} --force" for app in ("an_app", "frappe", "erpnext")] + [CLEAR],
                )

    def test_the_input_is_empty_by_default(self):
        block = re.search(r"(?ms)^      also_compile:\n(.*?)(?=^      [a-z_-]+:\n|^    secrets:)", self.text)
        self.assertIsNotNone(block, "the input is not declared")
        self.assertRegex(block.group(1), r'(?m)^        default: ""$')


if __name__ == "__main__":
    unittest.main()
