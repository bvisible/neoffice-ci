"""A `bench get-app` that dies after it renamed the app's folder passes at its next attempt.

`bench get-app` clones a repository named with dashes under that name, renames the folder to the app's own name
(neoffice-theme -> neoffice_theme), then installs it. Its --overwrite looks at the first name only. On 30.12.2026 an
install died after the rename, for a reason that was gone a minute later, and the four attempts that followed stopped on
« [Errno 39] Directory not empty »: a red suite whose tests never ran.

This plays the real steps of the workflow, for both test jobs, beside a `bench` that does what bench 5.31 does with the
folders (bench/app.py, get_app; bench/utils/app.py, get_app_name).

Run: python3 -m unittest scripts/test_retry_after_rename.py
"""

import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_frappe_major import DEFAULTS, SIXTEEN, WORKFLOW, Bench, expand, job, step_script  # noqa: E402

FLEET_16 = dict(SIXTEEN, frappe_major="fleet-16")
JOBS = ("tests", "tests-mini")

# $REPOS: the repositories that exist. $FAILS: how many installs die, all of them after the rename.
BENCH = r"""
echo "bench $*" >> "$CALLS"
[ "$1" = get-app ] || exit 0
for word in "$@"; do case "$word" in */*) url="$word" ;; esac; done
repo=$(basename "$url"); app=$(echo "$repo" | tr - _)
rm -rf "apps/$repo"
case " $REPOS " in *" $repo "*) ;; *) echo "fatal: repository not found"; exit 128 ;; esac
mkdir -p "apps/$repo"; echo > "apps/$repo/pyproject.toml"
if [ "$repo" != "$app" ]; then
  [ -d "apps/$app" ] && { echo "OSError: [Errno 39] Directory not empty: 'apps/$repo' -> 'apps/$app'"; exit 1; }
  mv "apps/$repo" "apps/$app"
fi
echo "$app" >> "$INSTALLS"
[ "$(wc -l < "$INSTALLS")" -gt "$FAILS" ] || { echo "Error occured during app install: uv pip install"; exit 167; }
"""


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class TestAnAttemptThatDiedAfterTheRename(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")

    def bench(self):
        bench = Bench()
        self.addCleanup(bench.close)
        bench.tool("bench", BENCH)
        # the only question the steps ask git: does the repository have a branch version-16?
        bench.tool("git", 'for w in "$@"; do case "$w" in */*/*) case " $REPOS " in *" ${w##*/} "*) '
                          'echo "0 refs/heads/version-16"; exit 0 ;; esac ;; esac; done; exit 128')
        (bench.home / "frappe-bench/env/bin").mkdir(parents=True)
        shutil.copy(shutil.which("true"), bench.home / "frappe-bench/env/bin/pip")
        # an app the bench already holds, that no attempt may touch
        (bench.tmp / "apps/frappe").mkdir(parents=True)
        return bench

    def play(self, bench, name, step, values, fails=1, repos="neoffice-theme"):
        script = expand(step_script(job(self.text, name), step), dict(DEFAULTS, **values))
        return bench.play(script, {
            "REPOS": repos,
            "FAILS": str(fails),
            "INSTALLS": str(bench.tmp / "installs"),
            "GITHUB_WORKSPACE": str(bench.tmp / "work" / "neoffice-theme"),
        })

    def passes_at_the_second_attempt(self, step, values, **more):
        for name in JOBS:
            with self.subTest(job=name):
                bench = self.bench()
                done = self.play(bench, name, step, values, **more)
                said = done.stdout + done.stderr
                self.assertEqual(done.returncode, 0, said)
                self.assertNotIn("Errno 39", said)
                self.assertEqual(said.count("::warning::attempt"), 1, said)
                self.assertEqual(sorted(p.name for p in (bench.tmp / "apps").iterdir()), ["frappe", "neoffice_theme"])

    def test_a_dependency_on_frappe_16(self):
        self.passes_at_the_second_attempt("Get dependency apps", dict(FLEET_16, install_apps="neoffice_theme"))

    def test_a_dependency_on_frappe_15(self):
        self.passes_at_the_second_attempt("Get dependency apps", {"install_apps": "neoffice_theme"})

    def test_the_app_under_test(self):
        self.passes_at_the_second_attempt("Get app under test", dict(FLEET_16, app="neoffice_theme"))

    def test_an_install_that_never_passes_still_fails_the_step(self):
        for name in JOBS:
            with self.subTest(job=name):
                done = self.play(
                    self.bench(), name, "Get dependency apps", dict(FLEET_16, install_apps="neoffice_theme"), fails=99
                )
                self.assertEqual(done.returncode, 167, done.stdout + done.stderr)
                self.assertIn("failed 5 times, giving up", done.stdout)

    def test_a_run_that_could_not_fetch_the_helper_still_gets_its_apps(self):
        helper = "Retry helper (a registry that answers 5xx for a minute is not a verdict on our code)"
        for name in JOBS:
            for step, values in (
                ("Get dependency apps", {"install_apps": "neoffice_theme"}),
                ("Get app under test", {"app": "neoffice_theme"}),
            ):
                with self.subTest(job=name, step=step):
                    bench = self.bench()
                    bench.tool("curl", "exit 22")
                    (bench.home / "ci_retry.sh").unlink()
                    self.assertEqual(self.play(bench, name, helper, {}).returncode, 0)
                    done = self.play(bench, name, step, dict(FLEET_16, **values), fails=0)
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                    self.assertNotIn("command not found", done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
