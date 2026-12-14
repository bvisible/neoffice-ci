"""The `switch_on_keys` input of frappe-app-ci.yml: site_config keys set to 1 before the apps are installed.

An app can sleep until a key of the site says otherwise (Commera: `commera_active`). On a site without the key
Frappe reads none of its hooks, `before_tests` and `after_install` included, so its suite runs against an app that
is not there (1 038 failures out of 2 362 on one Frappe 16 run were the company `before_tests` never created).
Every app of the fleet reads the workflow from `main`: without the input, the steps must do what they did before.

This plays the real "New site + install" step of both test jobs, `bench` replaced by a recorder.

Run: python3 -m unittest scripts/test_switch_on_keys.py
"""

import re
import shutil
import unittest

from test_frappe_major import DEFAULTS, WORKFLOW, Bench, expand, job, step_script

JOBS = ("tests", "tests-mini")
STEP = "New site + install"


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class TestTheSwitches(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")

    def calls(self, name, keys):
        values = dict(DEFAULTS, switch_on_keys=keys, app="an_app")
        bench = Bench()
        self.addCleanup(bench.close)
        script = expand(step_script(job(self.text, name), STEP), values)
        done = bench.play(script, extra_env={"CI_ASSET_PORT": "8000"})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return [c for c in bench.recorded() if c.startswith("bench ")]

    def test_without_the_input_no_key_is_written(self):
        for name in JOBS:
            with self.subTest(job=name):
                calls = self.calls(name, "")
                self.assertFalse([c for c in calls if re.search(r"set-config \S+ 1 --parse$", c)], calls)

    def test_each_key_is_set_to_1_before_the_first_app_is_installed(self):
        for name in JOBS:
            with self.subTest(job=name):
                calls = self.calls(name, "an_app_active, other_key")
                first_install = next(i for i, c in enumerate(calls) if " install-app " in c)
                for key in ("an_app_active", "other_key"):
                    line = f"bench --site test_site set-config {key} 1 --parse"
                    self.assertEqual(calls.count(line), 1, calls)
                    self.assertLess(calls.index(line), first_install, calls)

    def test_the_rest_of_the_step_does_not_change(self):
        for name in JOBS:
            with self.subTest(job=name):
                switched = self.calls(name, "an_app_active")
                switched.remove("bench --site test_site set-config an_app_active 1 --parse")
                self.assertEqual(switched, self.calls(name, ""))


class TestTheDeclaration(unittest.TestCase):
    def test_the_input_exists_and_is_empty_by_default(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        block = re.search(r"(?ms)^      switch_on_keys:\n(.*?)(?=^      [a-z_-]+:\n|^    secrets:)", text)
        self.assertIsNotNone(block, "the input is not declared")
        self.assertRegex(block.group(1), r"(?m)^        type: string$")
        self.assertRegex(block.group(1), r'(?m)^        default: ""$')


if __name__ == "__main__":
    unittest.main()
