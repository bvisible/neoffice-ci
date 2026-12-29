"""start-night.yml starts one of the two whole suites of a repository, and nothing else.

Our CI machine asks for the night with a token that may not start a workflow (HTTP 403 on 24.12.2026, the first night): the
repository starts it itself. The step is read from the workflow and run by a real shell, against a GitHub of the test.
"""

import http.server
import json
import os
import pathlib
import re
import subprocess
import textwrap
import threading
import unittest

TEXT = (pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows" / "start-night.yml").read_text(encoding="utf-8")
STEP = textwrap.dedent(re.search(r"(?ms)^        run: \|\n(.*)\Z", TEXT).group(1))


class TheNightIsStartedByTheRepository(unittest.TestCase):
    def setUp(self):
        asked = self.asked = []

        class GitHub(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                asked.append((self.path, body, self.headers["Authorization"]))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        self.server = http.server.HTTPServer(("127.0.0.1", 0), GitHub)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def start(self, workflow, default="version-15"):
        env = {
            "PATH": os.environ["PATH"],
            "TOKEN": "of-the-run",
            "WORKFLOW": workflow,
            "BRANCH": default,
            "GITHUB_REPOSITORY": "o/shop",
            "GITHUB_API_URL": f"http://127.0.0.1:{self.server.server_port}",
        }
        return subprocess.run(["bash", "-e", "-c", STEP], env=env, capture_output=True, text=True, timeout=30)

    def test_each_whole_suite_is_started_as_the_night_starts_it(self):
        for workflow in ("tests.yml", "tests-16.yml"):
            with self.subTest(workflow=workflow):
                self.asked.clear()
                done = self.start(workflow)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                path = f"/repos/o/shop/actions/workflows/{workflow}/dispatches"
                self.assertEqual(self.asked, [(path, {"ref": "version-15", "inputs": {"night": "true"}}, "Bearer of-the-run")])

    def test_each_suite_keeps_its_branch_once_version_16_is_the_default_one(self):
        """The suite on Frappe 15 played on version-16 would be red for a reason that is not the code's."""
        for workflow, branch in (("tests.yml", "version-15"), ("tests-16.yml", "version-16")):
            with self.subTest(workflow=workflow):
                self.asked.clear()
                self.assertEqual(self.start(workflow, default="version-16").returncode, 0)
                self.assertEqual([body["ref"] for _, body, _ in self.asked], [branch])

    def test_nothing_else_is_started_through_this_door(self):
        for workflow in ("", "deploy.yml", "tests.yml/../deploy.yml", "tests.yml\n", "$(touch x)"):
            with self.subTest(workflow=workflow):
                self.assertEqual(self.start(workflow).returncode, 1)
        self.assertEqual(self.asked, [])

    def test_what_the_machine_sends_never_enters_the_script_itself(self):
        self.assertNotIn("${{", STEP)
        self.assertEqual(TEXT.count("client_payload.workflow }}"), 1)


if __name__ == "__main__":
    unittest.main()
