"""The fork-markers workflow measures what the marker pass wrote from the tree the pass started on (neoffice-maintenance#2320).

actions/checkout takes the branch TIP when the job starts. When another job (build-frontend) pushed its compiled files
before that, the tip is ahead of the pushed sha, and `fork_markers.py verify --base <pushed sha>` read those files as
non-comment lines the pass had written: a correct pass was discarded and the run went red. The workflow now records the
checked-out tip and verifies the pass against it.

Run: python3 -m unittest scripts/test_fork_markers_workflow.py
"""

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
import fork_markers  # noqa: E402

WORKFLOW = Path(__file__).resolve().parents[1] / ".github" / "workflows" / "fork-markers.yml"


def commands(text, tool):
    """The lines of the workflow that run `fork_markers.py <tool>`, comments left out."""
    return [
        line.strip()
        for line in text.splitlines()
        if f"fork_markers.py {tool}" in line and not line.strip().startswith("#")
    ]


class TestTheWorkflowAnchorsThePassOnTheCheckedOutTip(unittest.TestCase):
    def setUp(self):
        self.text = WORKFLOW.read_text(encoding="utf-8")

    def test_the_range_step_records_the_tip_it_starts_from(self):
        step = self.text.split("- name: Resolve the range", 1)[1].split("- name: Check the markers", 1)[0]

        self.assertIn("TIP=$(git rev-parse HEAD)", step)
        self.assertIn('echo "tip=$TIP" >> "$GITHUB_OUTPUT"', step)

    def test_what_the_pass_wrote_is_measured_from_the_tip(self):
        for tool in ("verify", "format"):
            lines = commands(self.text, tool)
            self.assertTrue(lines, f"the workflow no longer runs fork_markers.py {tool}")
            for line in lines:
                with self.subTest(tool=tool):
                    self.assertIn('--base "${{ steps.range.outputs.tip }}"', line)

    def test_what_the_push_changed_is_still_measured_from_the_range(self):
        for line in commands(self.text, "check"):
            with self.subTest(line=line[:60]):
                self.assertNotIn("outputs.tip", line)
                self.assertIn("steps.range.outputs.base", line)


class TestAPassOnATreeAheadOfThePushedShaIsJudgedFromTheTip(unittest.TestCase):
    """The race itself, on a throwaway repository, with the real `verify`."""

    def setUp(self):
        self.repo = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.repo, True)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.commit({"app/code.py": "x = 1\n"}, "base")
        # the push: a change of ours with no marker
        self.pushed = self.commit({"app/code.py": "x = 2\n"}, "the push")
        # build-frontend pushed first in the meantime: compiled files no comment can be written into
        self.tip = self.commit({"app/public/assets/index-abc123.js": "console.log(1);\n"}, "frontend artifacts")
        # the marker pass, run on the checked-out tip: a comment and nothing else
        Path(self.repo, "app/code.py").write_text("# //// Neoffice — why x is 2\nx = 2\n", encoding="utf-8")

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.repo, check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self, files, message):
        for name, content in files.items():
            path = Path(self.repo, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "HEAD")

    def verify(self, base):
        with contextlib.redirect_stdout(io.StringIO()):
            return fork_markers.verify(self.repo, base, False)

    def test_judged_from_the_pushed_sha_the_files_that_arrived_meanwhile_count_against_the_pass(self):
        problems = self.verify(self.pushed)

        self.assertTrue(any("index-abc123.js" in p for p in problems), problems)

    def test_judged_from_the_tip_a_comment_only_pass_is_accepted(self):
        self.assertEqual(self.verify(self.tip), [])

    def test_judged_from_the_tip_a_pass_that_changes_code_is_still_refused(self):
        Path(self.repo, "app/code.py").write_text("# //// Neoffice — why\nx = 3\n", encoding="utf-8")

        problems = self.verify(self.tip)

        self.assertTrue(any("app/code.py" in p for p in problems), problems)


class TestEachBranchKeepsItsOwnCleanState(unittest.TestCase):
    """The real script of « Resolve the range », on a throwaway repository with both branches.

    29.12.2026: the first push of lms on version-16 was measured from the clean state of version-15. An upstream merge
    lies between the two, so 447 commits were judged instead of one, and an old line made the run red.
    """

    def setUp(self):
        self.origin, self.work, self.bin = (tempfile.mkdtemp() for _ in range(3))
        for folder in (self.origin, self.work, self.bin):
            self.addCleanup(shutil.rmtree, folder, True)
        subprocess.run(["git", "init", "-q", "--bare", self.origin], check=True)
        self.git("init", "-q", "-b", "version-15")
        self.git("config", "user.email", "t@example.com")
        self.git("config", "user.name", "t")
        self.git("remote", "add", "origin", self.origin)
        # no parent repository: the search for an upstream merge is not what is tested here
        gh = Path(self.bin, "gh")
        gh.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        gh.chmod(0o755)
        self.on_15 = self.commit("carried from version-15")
        self.git("push", "-q", "origin", "HEAD:refs/fork-markers/clean")
        self.git("checkout", "-q", "-b", "version-16")
        self.old_16 = self.commit("an old change of version-16")
        self.before = self.commit("what version-16 had before the push")
        self.head = self.commit("the push")

    def git(self, *args):
        return subprocess.run(
            ["git", *args], cwd=self.work, check=True, capture_output=True, text=True
        ).stdout.strip()

    def commit(self, message):
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def base_of_a_push(self, branch, before, head):
        step = WORKFLOW.read_text(encoding="utf-8").split("- name: Resolve the range", 1)[1]
        lines = step.split("run: |\n", 1)[1].split("\n      - name: ", 1)[0].splitlines()
        script = "\n".join(line[10:] for line in lines)
        for expression, value in {
            "inputs.base": "", "inputs.head": "", "github.sha": head, "github.event.before": before,
            "github.ref_name": branch, "github.repository": "bvisible/x",
        }.items():
            script = script.replace("${{ " + expression + " }}", value)
        self.assertNotIn("${{", script)
        output = Path(self.bin, "output")
        output.write_text("", encoding="utf-8")
        subprocess.run(
            ["bash", "-e", "-c", script], cwd=self.work, check=True, capture_output=True, text=True,
            env={**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "GITHUB_OUTPUT": str(output)},
        )
        return dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())["base"]

    def test_the_first_push_on_version_16_is_not_measured_from_the_clean_state_of_version_15(self):
        self.assertEqual(self.base_of_a_push("version-16", self.before, self.head), self.before)

    def test_version_16_is_measured_from_its_own_clean_state(self):
        self.git("push", "-q", "origin", f"{self.old_16}:refs/fork-markers/clean-version-16")

        self.assertEqual(self.base_of_a_push("version-16", self.before, self.head), self.old_16)

    def test_version_15_keeps_the_clean_state_it_had(self):
        self.git("checkout", "-q", "version-15")
        before = self.commit("an earlier push")
        head = self.commit("a push")

        self.assertEqual(self.base_of_a_push("version-15", before, head), self.on_15)

    def test_a_clean_run_is_remembered_under_the_name_of_its_branch(self):
        written = [line for line in WORKFLOW.read_text(encoding="utf-8").splitlines() if "git push" in line and "--force" in line]

        self.assertEqual(len(written), 2, written)
        for line in written:
            self.assertIn(":${{ steps.range.outputs.anchor }}", line)


class TestTheListOfCommitsIsNotAnArgument(unittest.TestCase):
    """One argument holds 128 KB on Linux: the messages of 447 commits did not fit, and the pass did not start."""

    def test_the_prompt_is_read_from_its_file(self):
        text = WORKFLOW.read_text(encoding="utf-8")

        self.assertNotIn('"$(cat /tmp/fm/prompt.txt)"', text)
        self.assertIn("< /tmp/fm/prompt.txt", text)

if __name__ == "__main__":
    unittest.main()
