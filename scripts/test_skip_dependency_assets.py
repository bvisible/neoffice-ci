"""`skip_dependency_assets` changes the commands that get the dependencies, and only when a caller asks for it.

Every app of the fleet reads frappe-app-ci.yml from `main`: a caller that says nothing about this input must run the
commands it always ran, letter for letter, on GitHub's runners as on our CI machine. The file is read as text (the self
tests install no YAML library) and the one expression of the input is replaced by what GitHub gives for it.
"""

import pathlib
import re
import unittest

WORKFLOW = pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows" / "frappe-app-ci.yml"
EXPRESSION = "${{ inputs.skip_dependency_assets && ' --skip-assets' || '' }}"
STEP = "      - name: Get dependency apps\n"

# The commands before the input existed (2026-12-24), one job's worth, and forget_app (ci_retry.sh, 2026-12-30).
COMMANDS = [
    "retry bench get-app erpnext https://github.com/frappe/erpnext --branch version-15 --overwrite",
    'get_dep_upstream() { forget_app "$dep"; bench get-app "$dep" "${src% *}" --branch "${src#* }" --overwrite; }',
    'bench get-app "$dep" "${AUTH}bvisible/${dep//_/-}" --branch version-15 --overwrite \\',
    '|| bench get-app "$dep" "${AUTH}bvisible/${dep}" --branch version-15 --overwrite',
]


def commands(text):
    return [line.strip() for line in text.splitlines() if "bench get-app" in line and not line.strip().startswith("#")]


class TheDependenciesAreGotWithoutTheirScreensOnlyWhenAsked(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")
        cls.steps = [re.split(r"(?m)^      - name: ", part)[0] for part in cls.text.split(STEP)[1:]]

    def test_the_step_is_in_the_two_test_jobs(self):
        self.assertEqual(len(self.steps), 2)

    def test_a_caller_that_says_nothing_runs_the_same_commands(self):
        for step in self.steps:
            self.assertEqual(commands(step.replace(EXPRESSION, "")), COMMANDS)

    def test_asked_every_dependency_skips_its_assets(self):
        for step in self.steps:
            for command in commands(step.replace(EXPRESSION, " --skip-assets")):
                with self.subTest(command=command):
                    self.assertEqual(command.count(" --overwrite --skip-assets"), 1)

    def test_nothing_else_reads_the_input_and_it_is_off_by_default(self):
        self.assertEqual(self.text.count("inputs.skip_dependency_assets"), 2 * len(COMMANDS))
        declared = re.search(r"(?ms)^      skip_dependency_assets:\n(.*?)(?=^      \w+:\n)", self.text).group(1)
        self.assertIn("        type: boolean\n        default: false\n", declared)


if __name__ == "__main__":
    unittest.main()
