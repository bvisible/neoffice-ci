"""scripts/ci_frappe_target.sh: where a bench for another Frappe major comes from, and what it refuses.

The build + tests jobs of frappe-app-ci.yml source this file when a caller asks for `frappe_major`. It pins upstream
frappe, erpnext and builder to the tags of the Mac mini's reference bench, and it refuses what it does not know before a
runner spends ten minutes on a bench init that cannot work.
"""

import os
import re
import subprocess
import unittest
from pathlib import Path

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ci_frappe_target.sh")
# What the reference bench of the Mac mini runs (note 44 of the Webshop notes, 14.12.2026): `git describe --tags` there.
REFERENCE = {"frappe": "v16.65.0", "erpnext": "v16.63.0", "builder": "v1.40.1"}


def run(body):
    return subprocess.run(["bash", "-c", f". '{HELPER}'\n{body}"], capture_output=True, text=True, timeout=60)


class TestTheTargetOfFrappe16(unittest.TestCase):
    def test_frappe_16_is_upstream_at_the_reference_tag(self):
        out = run('ci_frappe_target 16 3.14 24 false && echo "$FRAPPE_PATH $FRAPPE_BRANCH"')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn(f"https://github.com/frappe/frappe {REFERENCE['frappe']}", out.stdout.splitlines()[-1])

    def test_a_patch_release_of_python_is_accepted(self):
        self.assertEqual(run("ci_frappe_target 16 3.14.3 24 false").returncode, 0)

    def test_the_dependencies_are_upstream_at_the_reference_tags(self):
        for dep in ("erpnext", "builder"):
            with self.subTest(dep=dep):
                out = run(f"ci_frappe_dependency 16 {dep}")
                self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
                self.assertEqual(out.stdout.strip(), f"https://github.com/frappe/{dep} {REFERENCE[dep]}")

    def test_the_tags_are_tags_of_a_release_not_a_moving_branch(self):
        for ref in REFERENCE.values():
            self.assertRegex(ref, r"^v\d+\.\d+\.\d+$")


class TestWhatItRefuses(unittest.TestCase):
    def assertRefused(self, body, why):
        out = run(body)
        self.assertNotEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertRegex(out.stdout + out.stderr, r"::error::.*" + why)

    def test_a_major_it_does_not_know(self):
        self.assertRefused("ci_frappe_target 17 3.14 24 false", "no bench is known for Frappe 17")

    def test_python_3_12_cannot_run_frappe_16(self):
        self.assertRefused("ci_frappe_target 16 3.12 24 false", "Frappe 16 needs Python 3.14")

    def test_node_22_cannot_run_frappe_16(self):
        self.assertRefused("ci_frappe_target 16 3.14 22 false", "Frappe 16 needs Node 24")

    def test_an_upstream_preview_is_another_bench(self):
        self.assertRefused("ci_frappe_target 16 3.14 24 true", "upstream_preview")

    def test_a_dependency_it_does_not_list(self):
        self.assertRefused("ci_frappe_dependency 16 hrms", "no source is known for the dependency 'hrms'")

    def test_a_dependency_of_a_major_it_does_not_know(self):
        self.assertRefused("ci_frappe_dependency 17 erpnext", "no source is known for the dependency 'erpnext'")

    def test_the_refusal_of_a_dependency_leaves_stdout_empty(self):
        # the workflow reads the answer with $(...): an error annotation on stdout would be taken for a url
        out = run("ci_frappe_dependency 16 hrms")
        self.assertEqual(out.stdout, "")


class TestTheFileItself(unittest.TestCase):
    def test_every_pin_is_declared_once(self):
        text = Path(HELPER).read_text(encoding="utf-8")
        for name in ("FRAPPE", "ERPNEXT", "BUILDER"):
            self.assertEqual(len(re.findall(rf"^CI_FRAPPE_16_{name}_REF=", text, re.M)), 1)


if __name__ == "__main__":
    unittest.main()
