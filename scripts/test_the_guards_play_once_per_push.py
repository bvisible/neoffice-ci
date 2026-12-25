"""A workflow that calls frappe-app-ci.yml several times on one commit plays the guards of the code once.

A guard reads the code of the push: its answer is the same for every module that is tested beside it. On 2026-12-25 a
push of erpnext called the chain 30 times and played each guard 30 times: 270 jobs and 156 minutes of machine out of
294, on an account that runs twenty jobs at once, while the tests waited ten minutes on average. `guards: false` leaves
them to one call of the workflow. The gate and the tests themselves never depend on it.
"""

import re
import unittest

from test_mini_variant import WORKFLOW, job_block

GUARDS = (
    "client-names",
    "french-spaces",
    "semgrep-report",
    "whitelist-permissions",
    "dialogs",
    "mics",
    "decision-paths",
    "scan-writers",
    "site-keys",
)


def condition(block):
    found = re.search(r"^    if: \$\{\{ (.+?) \}\}\s*$", block, re.M)
    return found.group(1) if found else ""


class TestTheGuardsPlayOncePerPush(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text()

    def test_every_guard_asks_the_input_first(self):
        for job in GUARDS:
            with self.subTest(job=job):
                self.assertEqual(condition(job_block(self.text, job)).split(" && ")[0], "inputs.guards")

    def test_nothing_else_depends_on_it(self):
        """A call without the guards still plays its gate and its tests; a new job is told which side it is on."""
        jobs = re.findall(r"^  ([a-z][a-z-]*):\n", self.text.split("\njobs:\n")[1], re.M)
        self.assertEqual(
            sorted(set(jobs) - set(GUARDS)), ["gate", "light-check", "preview-mirrors-ci", "tests", "tests-mini"]
        )
        for job in set(jobs) - set(GUARDS):
            with self.subTest(job=job):
                self.assertNotIn("inputs.guards", job_block(self.text, job))

    def test_a_workflow_that_says_nothing_keeps_them(self):
        said = re.search(r"^      guards:\n(.*?)(?=^      [a-z_]+:\n|^    secrets:)", self.text, re.S | re.M)
        self.assertIsNotNone(said, "the input `guards` is missing")
        self.assertIn("type: boolean", said.group(1))
        self.assertIn("default: true", said.group(1))


if __name__ == "__main__":
    unittest.main()
