"""A pytest suite stopped at its ceiling names the test it was playing (ci_pytest_ceiling.py, and the step that loads it)."""

import importlib.util
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import unittest

HERE = pathlib.Path(__file__).resolve().parent
WORKFLOW = (HERE.parent / ".github" / "workflows" / "frappe-app-ci.yml").read_text(encoding="utf-8")
STEPS = [
    textwrap.dedent(script)
    for script in re.findall(
        r"(?ms)^      - name: Pytest \(suites invisible.*?^        run: \|\n(.*?)(?=^      - name: )", WORKFLOW
    )
]
SUITE = """
import time

import pytest


@pytest.mark.parametrize("who", ["Somebody"])
def test_slow(who):
    time.sleep(0.3)


def test_that_hangs():
    print("hanging", flush=True)
    open("hanging", "w").close()
    time.sleep(60)
"""


@unittest.skipUnless(importlib.util.find_spec("pytest"), "pytest is not installed")
class AStoppedSuiteSaysWhereItWas(unittest.TestCase):
    def setUp(self):
        self.home = pathlib.Path(tempfile.mkdtemp(prefix="ceiling-"))
        self.addCleanup(shutil.rmtree, self.home, True)

    def test_the_test_being_played_and_the_slowest_are_named_without_their_parameters(self):
        (self.home / "test_suite.py").write_text(SUITE)
        words = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "ci_pytest_ceiling", "test_suite.py"]
        env = {**os.environ, "PYTHONPATH": str(HERE)}
        with subprocess.Popen(words, cwd=self.home, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as run:
            for _ in range(200):
                if (self.home / "hanging").exists():
                    break
                try:
                    run.wait(0.1)
                except subprocess.TimeoutExpired:
                    pass
            run.send_signal(signal.SIGINT)
            said = run.communicate(timeout=30)[0]
        self.assertRegex(said, r"(?m)^it was playing test_suite\.py::test_that_hangs, for \d+ s$")
        self.assertRegex(said, r"(?m)^among the slowest: 0\.\d s test_suite\.py::test_slow$")
        self.assertNotIn("Somebody", said)

    def test_a_suite_that_ends_says_nothing_more(self):
        (self.home / "test_suite.py").write_text("def test_quick():\n    pass\n")
        words = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "ci_pytest_ceiling", "test_suite.py"]
        said = subprocess.run(
            words, cwd=self.home, env={**os.environ, "PYTHONPATH": str(HERE)}, capture_output=True, text=True, timeout=30
        ).stdout
        self.assertIn("1 passed", said)
        self.assertNotIn("slowest", said)

    @unittest.skipUnless(shutil.which("timeout"), "no `timeout` on this machine")
    def test_the_step_itself_names_the_test_its_ceiling_stopped(self):
        self.assertEqual(len(STEPS), 2)
        for script in STEPS:
            with self.subTest(step=STEPS.index(script)):
                shutil.rmtree(self.home / "bench", True)
                for folder in ("bench/sites", "bench/env/bin", "bench/apps/shop/shop/tests", "temp", "bin"):
                    (self.home / folder).mkdir(parents=True, exist_ok=True)
                (self.home / "temp/pytest-output.log").unlink(missing_ok=True)
                (self.home / "bench/apps/shop/shop/tests/test_suite.py").write_text(SUITE)
                for name, body in {
                    "bench/env/bin/python": f'exec {sys.executable} "$@"',
                    "bench/env/bin/pip": "exit 0",
                    "bin/curl": f'while [ "$1" != -o ]; do shift; done; cp "{HERE}/$(basename "$2")" "$2"',
                }.items():
                    (self.home / name).write_text(f"#!/bin/bash\n{body}\n")
                    (self.home / name).chmod(0o755)
                for said, value in (
                    ("${{ inputs.app }}", "shop"),
                    ("${{ inputs.pytest_paths }}", "shop/tests"),
                    ("${{ inputs.pytest_timeout_seconds }}", "5"),
                ):
                    script = script.replace(said, value)
                self.assertNotIn("${{", script)
                env = {
                    "PATH": f"{self.home}/bin:{os.environ['PATH']}",
                    "RUNNER_TEMP": str(self.home / "temp"),
                    "CONCERNED": "",
                    "HOME": str(self.home),
                }
                done = subprocess.run(
                    ["bash", "-e", "-c", script], cwd=self.home / "bench/sites", env=env, capture_output=True, text=True, timeout=60
                )
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                log = (self.home / "temp/pytest-output.log").read_text()
                self.assertRegex(log, r"stopped at its ceiling of 5 s")
                self.assertRegex(log, r"it was playing \S*test_suite\.py::test_that_hangs, for \d+ s")


if __name__ == "__main__":
    unittest.main()
