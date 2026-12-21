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


class TestOurOwnBranches(unittest.TestCase):
    """fleet-16: what the fleet runs after its move. `git ls-remote` is replaced by a table of repositories."""

    REMOTE = """
export CI_FLEET_16_WAIT=0
git() {
  [ "$1 $2" = "ls-remote --heads" ] || { echo "unexpected: git $*" >&2; return 9; }
  case "$3" in
    */bvisible/erpnext) printf 'aaa\\trefs/heads/version-15\\nbbb\\trefs/heads/version-16\\n' ;;
    */bvisible/neoffice-theme) printf 'ccc\\trefs/heads/version-15\\n' ;;
    */bvisible/swisspost_barcode) printf 'ddd\\trefs/heads/version-15\\n' ;;
    */bvisible/nothing) : ;;
    *) return 128 ;;
  esac
}
"""

    def source(self, dep, auth=""):
        return run(f"{self.REMOTE}\nci_frappe_dependency fleet-16 {dep} '{auth}'")

    def test_frappe_is_our_fork_at_version_16(self):
        out = run('ci_frappe_target fleet-16 3.14 24 false && echo "$FRAPPE_PATH $FRAPPE_BRANCH"')
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(out.stdout.splitlines()[-1], "https://github.com/bvisible/frappe version-16")

    def test_a_fork_is_taken_at_version_16(self):
        self.assertEqual(self.source("erpnext").stdout.strip(), "https://github.com/bvisible/erpnext version-16")

    def test_an_app_with_one_branch_is_taken_at_version_15(self):
        self.assertEqual(self.source("neoffice_theme").stdout.strip(), "https://github.com/bvisible/neoffice-theme version-15")

    def test_a_repository_named_with_underscores_is_found(self):
        self.assertEqual(self.source("swisspost_barcode").stdout.strip(), "https://github.com/bvisible/swisspost_barcode version-15")

    def test_a_private_app_is_read_with_the_token_and_the_refusal_does_not_show_it(self):
        auth = "https://x-access-token:SECRET@github.com/"
        self.assertEqual(self.source("neoffice_theme", auth).stdout.strip(), f"{auth}bvisible/neoffice-theme version-15")
        out = self.source("unknown_app", auth)
        self.assertNotEqual(out.returncode, 0)
        self.assertEqual(out.stdout, "")
        self.assertIn("::error::bvisible/unknown_app", out.stderr)
        self.assertNotIn("SECRET", out.stderr)

    def test_a_repository_without_either_branch_is_refused(self):
        self.assertNotEqual(self.source("nothing").returncode, 0)

    def test_it_needs_the_python_and_the_node_of_frappe_16_too(self):
        self.assertIn("needs Python 3.14", run("ci_frappe_target fleet-16 3.12 24 false").stdout)
        self.assertIn("needs Node 24", run("ci_frappe_target fleet-16 3.14 22 false").stdout)


class TestTheFileItself(unittest.TestCase):
    def test_every_pin_is_declared_once(self):
        text = Path(HELPER).read_text(encoding="utf-8")
        for name in ("FRAPPE", "ERPNEXT", "BUILDER"):
            self.assertEqual(len(re.findall(rf"^CI_FRAPPE_16_{name}_REF=", text, re.M)), 1)


if __name__ == "__main__":
    unittest.main()
