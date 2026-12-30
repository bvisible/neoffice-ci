"""No job of frappe-app-ci.yml starts the flow server of Frappe 16.

Frappe 16 starts a daemon, `flow serve`, each time a site is made or migrated (frappe/flow/daemon/lifecycle.py). It is
detached and its environment is scrubbed: neither the runner nor `ci-slot reap` can tell which job it belongs to, and its
bench, pid file included, is removed at the end of the job. On 2026-12-30 our CI machine carried 111 of them, 7.4 of its
24 GiB. No suite played here talks to it: the two test files that do are frappe's own, they start and stop their own server
and are played by frappe's workflow.

This plays the real "New site + install" step of both test jobs. `bench` is replaced by a stand-in that does what
Frappe 16 does with that daemon: it launches env/bin/flow when it is there, and only warns when it is not.

Run: python3 -m unittest scripts/test_no_flow_server.py
"""

import shutil
import unittest

from test_frappe_major import DEFAULTS, SIXTEEN, WORKFLOW, Bench, expand, job, step_names, step_script

JOBS = ("tests", "tests-mini")
STEP = "New site + install"
FLEET = dict(SIXTEEN, frappe_major="fleet-16")
LIKE_FRAPPE_16 = """echo "bench $*" >> "$CALLS"
case "$*" in
  new-site*|*' migrate'*)
    if [ -x env/bin/flow ]; then env/bin/flow serve; else echo "flow server not running: it is missing"; fi ;;
esac
exit 0"""


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class TestNoFlowServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")

    def calls(self, name, overrides, with_flow=True):
        bench = Bench()
        self.addCleanup(bench.close)
        bench.tool("bench", LIKE_FRAPPE_16)
        programs = bench.tmp / "env" / "bin"  # the step runs in the bench, which `play` makes its own folder
        programs.mkdir(parents=True)
        for program in ("python", "flow") if with_flow else ("python",):
            (programs / program).write_text(f'#!/bin/sh\necho "{program} $*" >> "$CALLS"\n')
            (programs / program).chmod(0o755)
        script = expand(step_script(job(self.text, name), STEP), dict(DEFAULTS, **overrides))
        done = bench.play(script, extra_env={"CI_ASSET_PORT": "8000"})
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue((programs / "python").exists(), "the rest of the bench is not touched")
        return bench.recorded()

    def test_the_stand_in_starts_the_server_as_frappe_does(self):
        """Without the step's own line the server starts: the tests below can fail."""
        bench = Bench()
        self.addCleanup(bench.close)
        bench.tool("bench", LIKE_FRAPPE_16)
        flow = bench.tmp / "env" / "bin" / "flow"
        flow.parent.mkdir(parents=True)
        flow.write_text('#!/bin/sh\necho "flow $*" >> "$CALLS"\n')
        flow.chmod(0o755)
        bench.play("bench new-site test_site")
        self.assertEqual(bench.recorded(), ["bench new-site test_site", "flow serve"])

    def test_no_server_is_started(self):
        for name in JOBS:
            for overrides in (FLEET, SIXTEEN, dict(FLEET, upstream_preview="true")):
                with self.subTest(job=name, overrides=overrides):
                    calls = self.calls(name, overrides)
                    self.assertFalse([c for c in calls if c.startswith("flow ")], calls)
                    self.assertTrue([c for c in calls if c.startswith("bench new-site")], calls)
                    self.assertIn("bench --site test_site install-app an_app", calls)

    def test_a_bench_without_the_program_is_installed_as_before(self):
        for name in JOBS:
            with self.subTest(job=name):
                self.assertEqual(self.calls(name, {}, with_flow=False), self.calls(name, {}))

    def test_nothing_after_that_step_installs_the_program_again(self):
        for name in JOBS:
            block = job(self.text, name)
            names = step_names(block)
            following = block.split(f"      - name: {names[names.index(STEP) + 1]}\n", 1)[1]
            after = "\n".join(line for line in following.splitlines() if not line.strip().startswith("#"))
            for installs in ("setup requirements", "get-app", "bench init", "pip install -e"):
                with self.subTest(job=name, installs=installs):
                    self.assertNotIn(installs, after)


if __name__ == "__main__":
    unittest.main()
