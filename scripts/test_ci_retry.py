"""scripts/ci_retry.sh: a command that fails for a moment is retried, a command that always fails still fails."""

import os
import shutil
import subprocess
import tempfile
import unittest

HELPER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ci_retry.sh")


def run(body, attempts="3"):
    """Run `body` in a bash that has sourced the helper, with no waiting between attempts."""
    env = dict(os.environ, CI_RETRY_DELAY="0")
    env.pop("CI_RETRY_ATTEMPTS", None)
    if attempts:
        env["CI_RETRY_ATTEMPTS"] = attempts
    return subprocess.run(
        ["bash", "-e", "-c", f". '{HELPER}'\n{body}"], capture_output=True, text=True, env=env, timeout=60
    )


class TestRetry(unittest.TestCase):
    def setUp(self):
        # a command that fails its first `fail_times` calls, then succeeds; the calls are counted in a file
        handle, self.counter = tempfile.mkstemp(prefix="retry-count-")
        os.close(handle)
        self.addCleanup(os.unlink, self.counter)
        self.flaky = f"""
        flaky() {{
          n=$(( $(cat '{self.counter}' 2>/dev/null || echo 0) + 1 )); echo $n > '{self.counter}'
          [ "$n" -gt "$1" ]
        }}
        """

    def calls(self):
        with open(self.counter) as handle:
            return int(handle.read() or 0)

    def test_a_command_that_passes_runs_once(self):
        out = run(self.flaky + "retry flaky 0")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(self.calls(), 1)
        self.assertNotIn("::warning::", out.stdout)

    def test_a_command_that_fails_twice_then_passes_gets_through(self):
        out = run(self.flaky + "retry flaky 2")
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(self.calls(), 3)
        self.assertEqual(out.stdout.count("::warning::attempt"), 2)

    def test_a_command_that_always_fails_fails_after_the_last_attempt_with_its_own_status(self):
        out = run("retry bash -c 'exit 7'")
        self.assertEqual(out.returncode, 7, out.stdout + out.stderr)
        self.assertIn("::error::'bash' failed 3 times", out.stdout)

    def test_the_number_of_attempts_is_the_one_asked_for(self):
        out = run(self.flaky + "retry flaky 99", attempts="5")
        self.assertEqual(out.returncode, 1)
        self.assertEqual(self.calls(), 5)

    def test_a_network_that_stays_poor_gets_five_attempts(self):
        out = run(self.flaky + "retry flaky 4", attempts=None)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(self.calls(), 5)

    def test_the_arguments_of_the_command_are_never_printed(self):
        # a `bench get-app` carries its access token in its arguments
        out = run("retry bash -c 'exit 1' --token SECRET-VALUE-123")
        self.assertNotIn("SECRET-VALUE-123", out.stdout + out.stderr)

    def test_a_failure_inside_the_function_called_by_retry_is_seen_through_its_last_command(self):
        # `set -e` is off inside a function called from `until`: the command that decides must come last
        out = run("step() { false; true; }\nretry step")
        self.assertEqual(out.returncode, 0)


class TestWhatAnAttemptLeftGoes(unittest.TestCase):
    """forget_app: the folder of one app, under its two names, and nothing else."""

    def left(self, name):
        bench = tempfile.mkdtemp(prefix="retry-bench-")
        self.addCleanup(shutil.rmtree, bench)
        for app in ("frappe", "neoffice-theme", "neoffice_theme", "neoffice_theme_two"):
            os.makedirs(os.path.join(bench, "apps", app, "inside"))
        out = run(f"cd '{bench}'\nforget_app {name}")
        self.assertEqual(out.returncode, 0, out.stderr)
        return sorted(os.listdir(os.path.join(bench, "apps")))

    def test_the_two_names_go_whichever_is_given(self):
        for name in ("neoffice_theme", "neoffice-theme"):
            with self.subTest(name=name):
                self.assertEqual(self.left(name), ["frappe", "neoffice_theme_two"])

    def test_no_name_takes_nothing(self):
        self.assertEqual(len(self.left("''")), 4)

    def test_an_app_that_is_not_there_is_not_an_error(self):
        self.assertEqual(len(self.left("hrms")), 4)


class TestTheDownloadsAreSlowToGiveUp(unittest.TestCase):
    """A connection that takes seconds to open is a slow network, not a broken app (23.12.2026)."""

    def setUp(self):
        self.bin = tempfile.mkdtemp(prefix="retry-node-")
        self.addCleanup(shutil.rmtree, self.bin)

    def node(self, body):
        path = os.path.join(self.bin, "node")
        with open(path, "w") as handle:
            handle.write(f"#!/bin/sh\n{body}\n")
        os.chmod(path, 0o755)

    def said(self, **env):
        kept = {k: v for k, v in os.environ.items() if not k.startswith(("UV_", "PIP_", "YARN_", "NODE_"))}
        kept["PATH"] = f"{self.bin}:/usr/bin:/bin"
        out = subprocess.run(["bash", "-e", "-c", f". '{HELPER}'\nenv"], capture_output=True, text=True, env={**kept, **env}, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return dict(line.split("=", 1) for line in out.stdout.splitlines() if "=" in line)

    def test_the_tools_of_the_step_wait_for_a_slow_connection(self):
        self.node("exit 0")
        env = self.said()
        self.assertEqual(env["UV_HTTP_CONNECT_TIMEOUT"], "60")
        self.assertEqual(env["YARN_NETWORK_TIMEOUT"], "600000")
        self.assertEqual(env["NODE_OPTIONS"], "--network-family-autoselection-attempt-timeout=10000")

    def test_what_the_caller_set_is_kept(self):
        self.node("exit 0")
        env = self.said(UV_HTTP_TIMEOUT="7", NODE_OPTIONS="--max-old-space-size=4096")
        self.assertEqual(env["UV_HTTP_TIMEOUT"], "7")
        self.assertTrue(env["NODE_OPTIONS"].startswith("--max-old-space-size=4096 --network-family"))

    def test_a_node_that_refuses_the_option_is_left_alone(self):
        self.node('case "$NODE_OPTIONS" in *autoselection*) exit 9;; esac')
        self.assertNotIn("NODE_OPTIONS", self.said())

    def test_a_step_without_node_goes_on(self):
        self.node("exit 127")
        self.assertNotIn("NODE_OPTIONS", self.said())


if __name__ == "__main__":
    unittest.main()
