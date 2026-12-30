"""`lightmode` reaches the parallel runner on both kinds of machine, and no app gets it without asking."""

import pathlib
import re
import unittest

RECIPE = pathlib.Path(__file__).resolve().parent.parent / ".github/workflows/frappe-app-ci.yml"


class TestLightmode(unittest.TestCase):
    def setUp(self):
        self.text = RECIPE.read_text()

    def test_every_call_of_the_parallel_runner_takes_it(self):
        calls = [line for line in self.text.splitlines() if "bench" in line and " run-parallel-tests " in line and "`" not in line]
        self.assertEqual(len(calls), 2)  # GitHub's machines, and ours
        for call in calls:
            self.assertIn("${{ inputs.lightmode && '--lightmode' || '' }}", call)

    def test_it_is_off_unless_the_app_asks(self):
        found = re.search(r"\n      lightmode:\n(.*?)\n      \w+:\n", self.text, re.S)
        self.assertRegex(found.group(1), r"default: false")


if __name__ == "__main__":
    unittest.main()
