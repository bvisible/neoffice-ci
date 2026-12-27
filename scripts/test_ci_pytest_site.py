"""The site is open for the pytest pass of an app that asks for it, and only for it (ci_pytest_site.py, and the step that loads it)."""

import importlib.util
import os
import pathlib
import re
import shutil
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
FRAPPE = """
import os
from types import SimpleNamespace

flags = SimpleNamespace(in_test=False)
db = SimpleNamespace(rollback=lambda: say("rollback"))


def say(what):
    with open(os.environ["SAID"], "a") as said:
        said.write(what + "\\n")


def init(site, sites_path):
    say(f"init {site} {sites_path}")


def connect():
    say(f"connect in_test={flags.in_test}")


def destroy():
    say("destroy")
"""
SUITE = """
import frappe

frappe.say("the file is read")


def test_that_reads_the_site():
    assert frappe.flags.in_test
"""


@unittest.skipUnless(importlib.util.find_spec("pytest"), "pytest is not installed")
class TheSiteIsOpenForAnAppThatAsks(unittest.TestCase):
    def setUp(self):
        self.home = pathlib.Path(tempfile.mkdtemp(prefix="site-"))
        self.addCleanup(shutil.rmtree, self.home, True)
        self.said = self.home / "said"
        (self.home / "lib").mkdir()

    def play(self, frappe=FRAPPE, suite=SUITE):
        (self.home / "lib/frappe.py").write_text(frappe)
        (self.home / "test_suite.py").write_text(suite)
        env = {**os.environ, "PYTHONPATH": f"{HERE}:{self.home}/lib", "SAID": str(self.said)}
        words = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "ci_pytest_site", "test_suite.py"]
        return subprocess.run(words, cwd=self.home, env=env, capture_output=True, text=True, timeout=30)

    def test_it_is_open_before_a_test_file_is_read_and_closed_with_nothing_kept(self):
        done = self.play()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(
            self.said.read_text().splitlines(),
            ["init test_site .", "connect in_test=True", "the file is read", "rollback", "destroy"],
        )

    def test_frappe_16_is_told_too_that_a_test_runs(self):
        done = self.play(FRAPPE + "\nin_test = False\n", SUITE + "    assert frappe.in_test\n")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_a_site_that_does_not_open_is_no_green(self):
        done = self.play(FRAPPE.replace('say(f"connect', 'raise RuntimeError("no such site"); say(f"connect'))
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("no such site", done.stdout + done.stderr)

    def test_the_step_opens_it_only_where_the_app_asks(self):
        self.assertEqual(len(STEPS), 2)
        for number, step in enumerate(STEPS):
            for asked in ("true", "false"):
                with self.subTest(step=number, asked=asked):
                    done, log = self.play_the_step(step, asked)
                    self.assertEqual(done.returncode, 0 if asked == "true" else 1, done.stdout + done.stderr + log)
                    self.assertEqual("connect in_test=True" in self.said.read_text(), asked == "true")

    def play_the_step(self, script, asked):
        shutil.rmtree(self.home / "bench", True)
        for folder in ("bench/sites", "bench/env/bin", "bench/apps/shop/shop/tests", "temp", "bin"):
            (self.home / folder).mkdir(parents=True, exist_ok=True)
        (self.home / "temp/pytest-output.log").unlink(missing_ok=True)
        self.said.unlink(missing_ok=True)
        (self.home / "lib/frappe.py").write_text(FRAPPE)
        (self.home / "bench/apps/shop/shop/tests/test_suite.py").write_text(SUITE)
        for name, body in {
            "bench/env/bin/python": f'export PYTHONPATH="$PYTHONPATH:{self.home}/lib"; exec {sys.executable} "$@"',
            "bench/env/bin/pip": "exit 0",
            "bin/curl": f'while [ "$1" != -o ]; do shift; done; cp "{HERE}/$(basename "$2")" "$2"',
            "bin/timeout": 'shift; exec "$@"',
        }.items():
            (self.home / name).write_text(f"#!/bin/bash\n{body}\n")
            (self.home / name).chmod(0o755)
        for said, value in (
            ("${{ inputs.app }}", "shop"),
            ("${{ inputs.pytest_paths }}", "shop/tests/test_suite.py"),
            ("${{ inputs.pytest_timeout_seconds }}", "30"),
            ("${{ inputs.pytest_site }}", asked),
        ):
            script = script.replace(said, value)
        self.assertNotIn("${{", script)
        env = {
            "PATH": f"{self.home}/bin:{os.environ['PATH']}",
            "RUNNER_TEMP": str(self.home / "temp"),
            "CONCERNED": "",
            "HOME": str(self.home),
            "SAID": str(self.said),
        }
        done = subprocess.run(
            ["bash", "-e", "-c", script], cwd=self.home / "bench/sites", env=env, capture_output=True, text=True, timeout=60
        )
        log = self.home / "temp/pytest-output.log"
        return done, log.read_text() if log.exists() else ""


if __name__ == "__main__":
    unittest.main()
