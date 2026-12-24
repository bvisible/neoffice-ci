"""The `frappe_major` input of frappe-app-ci.yml: a bench on another Frappe major, and nothing changed without it.

Every app and fork of the fleet reads this workflow from `main` at each run. The input exists for one caller (Commera's
Frappe 16 job, lot 1.6 of the Webshop migration) and its default must change NOTHING for the others. This plays the
real steps of the workflow, read from the file, with `bench` and its neighbours replaced by recorders:

  - without the input the bench init, the dependency clones and the throttle are what they were before;
  - with `16` the bench is upstream's, at the pinned tags, with the throttle lifted;
  - a Frappe 16 run reports nothing to the hub, whatever happens;
  - both test jobs (GitHub's and our machine's) carry the same handling.

Run: python3 -m unittest scripts/test_frappe_major.py
"""

import os
import re
import shutil
import stat
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent
WORKFLOW = SCRIPTS.parent / ".github" / "workflows" / "frappe-app-ci.yml"
HELPER = SCRIPTS / "ci_frappe_target.sh"
RETRY = SCRIPTS / "ci_retry.sh"

DEFAULTS = {
    "app": "an_app",
    "install_apps": "erpnext,builder",
    "python-version": "3.12",
    "node_version": "22",
    "upstream_preview": "false",
    "frappe_major": "",
    "skip_build": "false",
    "skip_dependency_assets": "false",
    "switch_on_keys": "",
}
SIXTEEN = {"python-version": "3.14", "node_version": "24", "frappe_major": "16"}


def job(text, name):
    match = re.search(rf"(?ms)^  {re.escape(name)}:\n(.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)", text)
    if not match:
        raise AssertionError(f"job {name!r} not found")
    return match.group(1)


def step_names(block):
    return re.findall(r"^      - name: (.+?)\s*$", block, re.M)


def step_script(block, name):
    """The `run: |` block of a step, as the runner would get it before it expands the expressions."""
    step = re.search(rf"(?ms)^      - name: {re.escape(name)}\n(.*?)(?=^      - name: |\Z)", block)
    if not step:
        raise AssertionError(f"step {name!r} not found")
    body = re.search(r"(?m)^        run: \|\n((?:^ {10}[^\n]*\n|^\n)+)", step.group(1))
    if not body:
        raise AssertionError(f"step {name!r} has no run block")
    return textwrap.dedent(body.group(1))


def expand(script, values):
    def value(match):
        return values[match.group(1)]

    out = re.sub(r"\$\{\{\s*inputs\.([A-Za-z0-9_-]+)\s*\}\}", value, script)
    # `inputs.x && ' --option' || ''`: the option when the input is true, nothing otherwise
    out = re.sub(
        r"\$\{\{\s*inputs\.([A-Za-z0-9_-]+) && '([^']*)' \|\| ''\s*\}\}",
        lambda match: match.group(2) if values[match.group(1)] == "true" else "",
        out,
    )
    out = re.sub(r"\$\{\{\s*secrets\.FLEET_READ_TOKEN\s*\}\}", "", out)  # no token: the deps are public
    assert "${{" not in out, "an expression the test does not know is left: " + out[out.index("${{") :][:80]
    return out


class Bench:
    """A temporary HOME and a PATH of recorders: what the steps call is written to `calls`."""

    def __init__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="frappe-major-"))
        self.home = self.tmp / "home"
        self.bin = self.tmp / "bin"
        self.calls = self.tmp / "calls"
        self.home.mkdir()
        self.bin.mkdir()
        shutil.copy(RETRY, self.home / "ci_retry.sh")
        # fetched by the step "Frappe target" in a real run, which the steps played here come after
        shutil.copy(HELPER, self.home / "ci_frappe_target.sh")
        self.tool("bench", 'echo "bench $*" >> "$CALLS"\n[ "$1" = init ] && mkdir -p "$HOME/frappe-bench/env/bin" && '
                  'for t in pip python; do printf "#!/bin/sh\\nexit 0\\n" > "$HOME/frappe-bench/env/bin/$t"; '
                  'chmod +x "$HOME/frappe-bench/env/bin/$t"; done\nexit 0')
        for name in ("pip", "python", "mariadb"):
            self.tool(name, f'echo "{name} $*" >> "$CALLS"\nexit 0')
        # the helper is fetched from GitHub by the runner: here it is the file of this checkout
        self.tool("curl", 'while [ $# -gt 0 ]; do [ "$1" = -o ] && out="$2"; shift; done\ncp "$HELPER" "$out"')

    def tool(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body + "\n")
        path.chmod(path.stat().st_mode | stat.S_IEXEC)

    def play(self, script, extra_env=None):
        env = {
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "HOME": str(self.home),
            "CALLS": str(self.calls),
            "HELPER": str(HELPER),
            "CI_RETRY_DELAY": "0",
            "GITHUB_WORKSPACE": str(self.tmp),
            "FLEET_READ_TOKEN": "",
        }
        env.update(extra_env or {})
        return subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True, cwd=self.tmp, timeout=60)

    def recorded(self):
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


@unittest.skipUnless(shutil.which("bash"), "needs bash")
class TestTheStepsPlayed(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")
        cls.tests = job(cls.text, "tests")

    def play(self, step, overrides=None):
        values = dict(DEFAULTS, **(overrides or {}))
        bench = Bench()
        self.addCleanup(bench.close)
        done = bench.play(expand(step_script(self.tests, step), values))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return bench.recorded()

    def init_args(self, overrides=None):
        calls = self.play("Init bench (bvisible/frappe version-15 — the fleet's frappe)", overrides)
        init = [c for c in calls if c.startswith("bench init")]
        self.assertEqual(len(init), 1, calls)
        return init[0]

    def test_without_the_input_the_bench_is_the_fleets_fork(self):
        init = self.init_args()
        self.assertIn("--frappe-path https://github.com/bvisible/frappe", init)
        self.assertIn("--frappe-branch version-15", init)

    def test_an_upstream_preview_is_untouched(self):
        init = self.init_args({"upstream_preview": "true"})
        self.assertIn("--frappe-path https://github.com/frappe/frappe", init)
        self.assertIn("--frappe-branch version-15", init)

    def test_frappe_16_is_upstream_at_the_pinned_tag(self):
        init = self.init_args(SIXTEEN)
        self.assertIn("--frappe-path https://github.com/frappe/frappe", init)
        self.assertIn("--frappe-branch v16.65.0", init)

    def test_the_dependencies_are_the_forks_without_the_input(self):
        calls = [c for c in self.play("Get dependency apps") if c.startswith("bench get-app")]
        self.assertEqual(
            calls,
            [
                "bench get-app erpnext https://github.com/bvisible/erpnext --branch version-15 --overwrite",
                "bench get-app builder https://github.com/bvisible/builder --branch version-15 --overwrite",
            ],
        )

    def test_the_dependencies_of_frappe_16_are_upstreams_at_their_tags(self):
        calls = [c for c in self.play("Get dependency apps", SIXTEEN) if c.startswith("bench get-app")]
        self.assertEqual(
            calls,
            [
                "bench get-app erpnext https://github.com/frappe/erpnext --branch v16.63.0 --overwrite",
                "bench get-app builder https://github.com/frappe/builder --branch v1.40.1 --overwrite",
            ],
        )

    def test_the_screens_of_the_dependencies_are_left_out_only_when_asked(self):
        for frappe in ({}, SIXTEEN, {"frappe_major": "fleet-16"}):
            with self.subTest(frappe=frappe):
                asked = dict(frappe, skip_dependency_assets="true")
                before = [c for c in self.play("Get dependency apps", frappe) if c.startswith("bench get-app")]
                after = [c for c in self.play("Get dependency apps", asked) if c.startswith("bench get-app")]
                self.assertTrue(before)
                self.assertFalse([c for c in before if "--skip-assets" in c], before)
                self.assertEqual(after, [c + " --skip-assets" for c in before])

    def test_a_dependency_frappe_16_has_no_source_for_stops_the_run(self):
        values = dict(DEFAULTS, **SIXTEEN, install_apps="erpnext,hrms")
        bench = Bench()
        self.addCleanup(bench.close)
        done = bench.play(expand(step_script(self.tests, "Get dependency apps"), values))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("no source is known for the dependency 'hrms'", done.stdout + done.stderr)

    def throttle(self, overrides=None):
        calls = self.play("New site + install", overrides)
        return [c for c in calls if "throttle_user_limit" in c]

    def test_the_throttle_is_what_it_was_without_the_input(self):
        self.assertEqual(self.throttle(), ["bench --site test_site set-config throttle_user_limit 1000 --parse"])

    def test_the_queue_is_lifted_on_frappe_16_only(self):
        """No worker empties the queue of a test job, and Frappe 16 refuses the 551st job: the end of a long suite went red."""
        lifted = "bench --site test_site set-config max_queued_jobs 1000000 --parse"
        for overrides, wanted in ((None, []), (SIXTEEN, [lifted])):
            with self.subTest(overrides=overrides):
                calls = self.play("New site + install", overrides)
                self.assertEqual([c for c in calls if "max_queued_jobs" in c], wanted)

    def test_the_throttle_is_lifted_on_frappe_16(self):
        self.assertEqual(self.throttle(SIXTEEN), ["bench --site test_site set-config throttle_user_limit 100000 --parse"])

    def test_the_target_step_accepts_what_the_caller_of_frappe_16_passes(self):
        self.play("Frappe target (only when a Frappe major is asked)", SIXTEEN)

    def test_the_target_step_stops_a_caller_that_forgot_python_3_14(self):
        values = dict(DEFAULTS, frappe_major="16")  # Python 3.12 and Node 22: the defaults
        bench = Bench()
        self.addCleanup(bench.close)
        done = bench.play(expand(step_script(self.tests, "Frappe target (only when a Frappe major is asked)"), values))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("Frappe 16 needs Python 3.14", done.stdout + done.stderr)


class TestWhatTheStepsAreSkippedFor(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")

    def test_the_input_exists_and_is_empty_by_default(self):
        block = re.search(r"(?ms)^      frappe_major:\n(.*?)(?=^      [a-z_-]+:\n|^    secrets:)", self.text)
        self.assertIsNotNone(block, "the input is not declared")
        self.assertRegex(block.group(1), r'(?m)^        type: string$')
        self.assertRegex(block.group(1), r'(?m)^        default: ""$')

    def test_the_target_step_only_runs_when_the_input_is_given(self):
        for name in ("tests", "tests-mini"):
            with self.subTest(job=name):
                step = re.search(
                    r"(?ms)^      - name: Frappe target \(only when a Frappe major is asked\)\n(.*?)(?=^      - name: )",
                    job(self.text, name),
                )
                self.assertRegex(step.group(1), r"(?m)^        if: \$\{\{ inputs.frappe_major != '' \}\}$")

    def test_a_frappe_16_run_reports_nothing_to_the_hub(self):
        for name in ("tests", "tests-mini"):
            with self.subTest(job=name):
                step = re.search(
                    r"(?ms)^      - name: Report to the fleet tracker \(via the hub\)\n(.*?)(?=^      - name: |\Z)",
                    job(self.text, name),
                )
                condition = re.search(r"(?m)^        if: (.+)$", step.group(1)).group(1)
                self.assertIn("inputs.frappe_major == ''", condition)
                # our own branches report, in a lane only: their issue is not the one of Frappe 15
                self.assertIn("(inputs.frappe_major == 'fleet-16' && inputs.lane != '')", condition)
                self.assertEqual(condition.count("frappe_major"), 2)
                self.assertIn("(success() || failure())", condition)

    def test_both_test_jobs_handle_the_input_the_same_way(self):
        github, machine = job(self.text, "tests"), job(self.text, "tests-mini")
        self.assertEqual(github.count("inputs.frappe_major"), machine.count("inputs.frappe_major"))
        self.assertEqual(github.count("ci_frappe_target"), machine.count("ci_frappe_target"))
        for needle in ('--frappe-branch "$FRAPPE_BRANCH"', "ci_frappe_dependency", "throttle=100000"):
            with self.subTest(needle=needle):
                self.assertEqual(github.count(needle), 1)
                self.assertEqual(machine.count(needle), 1)

    def test_erpnext_gets_its_test_data_on_both_majors(self):
        for name in ("tests", "tests-mini"):
            with self.subTest(job=name):
                script = step_script(job(self.text, name), "Bootstrap erpnext test data")
                major, _, fleet = script[script.index('if [ -n "${{ inputs.frappe_major }}" ]') :].partition("else\n")
                self.assertIn("ci_erpnext_16_test_data.py test_site", major)
                self.assertNotIn("before_tests\n", major)
                self.assertIn("execute erpnext.setup.utils.before_tests", fleet)

    def test_both_jobs_install_the_helper_before_they_use_it(self):
        for name in ("tests", "tests-mini"):
            with self.subTest(job=name):
                names = step_names(job(self.text, name))
                init = next(n for n in names if n.startswith("Init bench"))
                self.assertLess(names.index("Frappe target (only when a Frappe major is asked)"), names.index(init))

if __name__ == "__main__":
    unittest.main()
