"""The nightly translation reads and pushes ONE branch of the app: the one its caller names, version-15 when it names none.

translate-po.yml named version-15 in its checkout and again in its push. The CRM's home page exists on version-16 only, so
no night could reach its texts. A caller may now ask for another branch: reading one and pushing to the other would put
the catalogue of one version of the app over the other's, which nothing would notice. Read from the file, without a YAML
library, like test_mini_variant.py.
"""

import pathlib
import re
import unittest

WORKFLOW = pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows" / "translate-po.yml"


class TheNightReadsAndPushesTheSameBranch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")
        cls.job = cls.text.split("\njobs:\n", 1)[1]

    def default_of(self, name):
        block = re.search(rf"^      {re.escape(name)}:\n((?:        .*\n|\n)+)", self.text, re.M)
        self.assertIsNotNone(block, f"no input {name}")
        return re.search(r"^        default: (.+)$", block.group(1), re.M).group(1)

    def test_the_branch_read_is_the_branch_pushed(self):
        self.assertRegex(self.job, r"(?m)^          ref: \$\{\{ inputs\.app_ref \}\}$")
        pushes = re.findall(r"git push .*", self.job)
        self.assertEqual(pushes, ['git push origin "HEAD:${{ inputs.app_ref }}"'])

    def test_a_caller_that_names_nothing_gets_what_it_always_had(self):
        self.assertEqual(self.default_of("app_ref"), '"version-15"')
        self.assertEqual(self.default_of("frappe_major"), '""')
        self.assertEqual(self.default_of("skip_build"), "false")
        self.assertIn("FRAPPE_PATH=https://github.com/bvisible/frappe\n          FRAPPE_BRANCH=version-15\n", self.job)

    def test_another_major_is_read_from_the_shared_list(self):
        self.assertIn('ci_frappe_target "${{ inputs.frappe_major }}"', self.job)
        self.assertIn('ci_frappe_dependency "${{ inputs.frappe_major }}"', self.job)


if __name__ == "__main__":
    unittest.main()
