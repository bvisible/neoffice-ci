"""A run on our Frappe 16 branches tells the hub which commit it tested, and any other run reports as it did.

GitHub files a scheduled run under the head of the default branch, while « Tests on Frappe 16 » checks out `app_ref: version-16`.
No commit of version-16 has a run of its own (the carry pushes it with GitHub's own token, which starts no workflow), so nothing
said which of its commits had passed, and a shared server on Frappe 16 would have received no news at all. This plays the report
step of both jobs, read from the workflow, with `curl` replaced by a recorder and with real git repositories.

Run: python3 -m unittest scripts/test_report_says_what_it_tested.py
"""

import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

from test_frappe_major import WORKFLOW, job, step_script

STEP = "Report to the fleet tracker (via the hub)"
RUN = {
    "inputs.app": "an_app",
    "inputs.frappe_major": "",
    "inputs.lane": "",
    "inputs.pytest_blocking": "false",
    "inputs.upstream_preview": "false",
    "job.status": "success",
    "github.repository": "bvisible/an-app",
    "github.sha": "f" * 40,
    "github.ref_name": "version-15",
    "github.server_url": "https://github.com",
    "github.run_id": "1",
}


@unittest.skipUnless(shutil.which("bash") and shutil.which("git"), "needs bash and git")
class TheReportSaysWhatItTested(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text = WORKFLOW.read_text(encoding="utf-8")
        cls.steps = {name: step_script(job(text, name), STEP) for name in ("tests", "tests-mini")}

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="report-tested-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        (self.tmp / "bin").mkdir()
        curl = self.tmp / "bin" / "curl"
        curl.write_text('#!/bin/sh\nfor a in "$@"; do echo "$a" >> "$SENT"; done\necho \'{"message": {"ok": true}}\'\n')
        curl.chmod(curl.stat().st_mode | stat.S_IEXEC)

    def repository(self, *parts):
        """A repository with one commit; returns that commit."""
        folder = self.tmp.joinpath(*parts)
        folder.mkdir(parents=True)
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", str(folder)]
        subprocess.run([*git, "init", "-q"], check=True)
        subprocess.run([*git, "commit", "-q", "--allow-empty", "-m", "/".join(parts)], check=True)
        return subprocess.run([*git, "rev-parse", "HEAD"], check=True, capture_output=True, text=True).stdout.strip()

    def report(self, job_name, tested_ref="version-15", **changes):
        values = dict(RUN, **{key.replace("__", "."): value for key, value in changes.items()})
        script = re.sub(r"\$\{\{\s*([A-Za-z0-9_.-]+)\s*\}\}", lambda found: values[found.group(1)], self.steps[job_name])
        self.assertNotIn("${{", script)
        sent = self.tmp / f"sent-{job_name}"
        env = {
            "PATH": f"{self.tmp / 'bin'}:{os.environ['PATH']}",
            "HOME": str(self.tmp),
            "SENT": str(sent),
            "CI_SECRET": "a secret",
            "TESTED_REF": tested_ref,
            "RUNNER_TEMP": str(self.tmp),
            "GITHUB_WORKSPACE": str(self.tmp / "workspace"),
        }
        done = subprocess.run(["bash", "-e", "-c", script], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return dict(line.split("=", 1) for line in sent.read_text().splitlines() if re.match(r"[a-z_]+=", line))

    def test_a_run_on_our_frappe_16_names_the_commit_and_its_bench(self):
        tested = self.repository("workspace")
        frappe = self.repository("frappe-bench", "apps", "frappe")
        erpnext = self.repository("frappe-bench", "apps", "erpnext")
        for name in self.steps:
            with self.subTest(job=name):
                said = self.report(name, "version-16", inputs__frappe_major="fleet-16", inputs__lane="suite-16")
                self.assertEqual(said["tested_ref"], "version-16")
                self.assertEqual(said["tested_sha"], tested)
                self.assertEqual(said["bench"], f"frappe={frappe} erpnext={erpnext}")
                self.assertEqual((said["sha"], said["lane"]), ("f" * 40, "suite-16"))

    def test_an_app_tested_without_erpnext_says_frappe_alone(self):
        self.repository("workspace")
        frappe = self.repository("frappe-bench", "apps", "frappe")
        for name in self.steps:
            with self.subTest(job=name):
                said = self.report(name, "version-16", inputs__frappe_major="fleet-16", inputs__lane="suite-16")
                self.assertEqual(said["bench"], f"frappe={frappe}")

    def test_a_red_before_the_bench_existed_still_reports(self):
        self.repository("workspace")
        for name in self.steps:
            with self.subTest(job=name):
                said = self.report(
                    name, "version-16", inputs__frappe_major="fleet-16", inputs__lane="suite-16", job__status="failure"
                )
                self.assertEqual((said["conclusion"], said["bench"]), ("failure", ""))

    def test_a_run_of_the_fleets_bench_reports_as_before(self):
        self.repository("workspace")
        for name in self.steps:
            with self.subTest(job=name):
                said = self.report(name)
                self.assertFalse({"tested_ref", "tested_sha", "bench"} & set(said), said)
                self.assertEqual((said["sha"], said["ref"]), ("f" * 40, "version-15"))

    def test_the_branch_said_is_the_one_checked_out(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(text.count("          TESTED_REF: ${{ inputs.app_ref || github.ref_name }}\n"), 2)


if __name__ == "__main__":
    unittest.main()
