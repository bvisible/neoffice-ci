"""What ERPNext's own suite needs of the bench on Frappe 16, asked by the caller and laid on both kinds of machine: the clock of its
test site, a Chrome, and its own rate provider (its tests mock the provider's address and refuse every other call)."""

import pathlib
import re
import unittest

RECIPE = pathlib.Path(__file__).resolve().parent.parent / ".github/workflows/frappe-app-ci.yml"


class TestTheBenchOfErpnextsOwnSuite(unittest.TestCase):
    def setUp(self):
        text = RECIPE.read_text()
        self.inputs = text[: text.index("\njobs:\n")]
        github, ours = text.index("\n  tests:\n"), text.index("\n  tests-mini:\n")
        self.jobs = {"github": text[github:ours], "ours": text[ours:]}

    def step(self, job, name):
        found = re.search(rf"\n      - name: {re.escape(name)}.*?(?=\n      - name: |\Z)", self.jobs[job], re.S)
        self.assertIsNotNone(found, f"{job}: no step « {name} »")
        return found.group(0)

    def test_the_clock_is_set_before_the_bench_is_made(self):
        for job in self.jobs:
            step = self.step(job, "Clock of the machine")
            self.assertIn("if: ${{ inputs.time_zone != '' }}", step)
            self.assertIn('echo "TZ=${{ inputs.time_zone }}" >> "$GITHUB_ENV"', step)
            self.assertLess(self.jobs[job].index("- name: Clock of the machine"), self.jobs[job].index("- name: Init bench"))

    def test_the_database_has_the_same_clock_where_it_is_ours_alone(self):
        self.assertIn("SET GLOBAL time_zone = '${{ inputs.time_zone }}'", self.step("github", "Clock of the machine"))
        self.assertNotIn("SET GLOBAL time_zone", self.jobs["ours"])  # one server for every suite of our machine

    def test_chrome_is_there_before_the_tests(self):
        for job in self.jobs:
            step = self.step(job, "Chrome for the PDFs")
            self.assertIn("if: ${{ inputs.setup_chrome }}", step)
            self.assertIn("bench setup-chrome", step)
            self.assertLess(self.jobs[job].index("- name: Chrome for the PDFs"), self.jobs[job].index("- name: Run tests"))

    def test_erpnexts_own_suite_keeps_its_rate_provider_on_a_frappe_major(self):
        asked = "if: (inputs.app == 'erpnext' && inputs.frappe_major == '') || contains(inputs.install_apps, 'erpnext')"
        for job in self.jobs:
            self.assertIn(asked, self.step(job, "Serve exchange rates locally"))

    def test_nothing_changes_for_an_app_that_does_not_ask(self):
        for name, value in (("time_zone", '""'), ("setup_chrome", "false")):
            block = re.search(rf"\n      {name}:\n(.*?)(?=\n      \w[\w-]*:\n|\n    \w|\Z)", self.inputs, re.S)
            self.assertIsNotNone(block, name)
            self.assertIn(f"default: {value}", block.group(1))


if __name__ == "__main__":
    unittest.main()
