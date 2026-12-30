"""Every job that may run on our CI machine takes Python 3.14 from scripts/ci_python_314.sh, never from setup-python.

The machine's tool cache holds 3.10 to 3.12 and belongs to root: setup-python dies there on « mkdir: cannot create directory
'/opt/hostedtoolcache/Python/3.14.11': Permission denied ». The tests and the carry knew it, the translation robot did not: on
2026-12-30, the first morning its callers asked for Frappe 16, it stopped there in each private repository, before a string was
read.

The conditions of the steps are read as GitHub reads them, for each machine and each version of Python.

Run: python3 -m unittest scripts/test_python_314_on_our_machine.py
"""

import re
import unittest
from pathlib import Path

WORKFLOWS = Path(__file__).resolve().parents[1] / ".github" / "workflows"
SETUP, HELPER = "actions/setup-python@", "ci_python_314.sh"
OURS, GITHUB = "neoffice-mini", ""


def jobs_of_our_machine():
    """(file, job, its text) of each job whose `runs-on` names our machine."""
    for path in sorted(WORKFLOWS.glob("*.yml")):
        body = path.read_text(encoding="utf-8").split("\njobs:\n", 1)[-1]
        for part in re.split(r"(?m)^(?=  [\w-]+:\s*$)", body):
            runs_on = re.search(r"(?m)^    runs-on:.*$", part)
            if runs_on and "self-hosted" in runs_on.group():
                yield path.name, part.split(":", 1)[0].strip(), part


def steps(job):
    """The steps of a job, comments left out."""
    lines = [line for line in job.split("    steps:\n", 1)[-1].splitlines() if not line.lstrip().startswith("#")]
    return re.split(r"(?m)^(?=      - )", "\n".join(lines))


def runs(step, machine, version):
    """Whether the step runs, by its `if:`. Anything else than what these conditions use is an error, never a guess."""
    found = re.search(r"(?m)^        if:\s*(.+)$", step)
    if not found:
        return True
    said = re.sub(r"^\$\{\{\s*|\s*\}\}$", "", found.group(1).strip())
    said = said.replace("vars.CI_RUNNER", repr(machine)).replace("inputs.python-version", repr(version))
    said = re.sub(r"startsWith\(('[^']*'), ('[^']*')\)", lambda m: str(eval(m[1]).startswith(eval(m[2]))), said)
    said = re.sub(r"!(?!=)", " not ", said.replace("&&", " and ").replace("||", " or "))
    if not re.fullmatch(r"(?:'[\w.-]*'|True|False|and|or|not|==|!=|[()\s])+", said):
        raise AssertionError(f"a condition this test cannot read: {found.group(1)}")
    return bool(eval(said.strip()))


def python_of(job, machine, version):
    """The steps that give this job its Python: "setup-python", "our script", both or none."""
    given = []
    for step in steps(job):
        for mark, name in ((SETUP, "setup-python"), (HELPER, "our script")):
            if mark in step and runs(step, machine, asked(step, version)):
                given.append(name)
    return given


def asked(step, version):
    """The version a step asks for: its own when it is written there, the caller's otherwise."""
    written = re.search(r'python-version:\s*"([\d.]+)"', step)
    return written.group(1) if written else version


class TestPython314OnOurMachine(unittest.TestCase):
    def setUp(self):
        self.jobs = [row for row in jobs_of_our_machine() if SETUP in row[2]]

    def test_the_jobs_are_found(self):
        self.assertLessEqual(
            {("carry-to-16.yml", "carry"), ("frappe-app-ci.yml", "tests-mini"), ("translate-po.yml", "translate")},
            {(file, job) for file, job, _text in self.jobs},
        )

    def test_there_python_314_comes_from_our_script_alone(self):
        for file, job, text in self.jobs:
            with self.subTest(file=file, job=job):
                self.assertEqual(python_of(text, OURS, "3.14"), ["our script"])
                self.assertEqual(python_of(text, OURS, "3.14.11"), ["our script"])

    def test_an_older_python_and_the_machines_of_github_keep_setup_python(self):
        text = next(text for file, _job, text in self.jobs if file == "translate-po.yml")
        for machine, version in ((OURS, "3.12"), (GITHUB, "3.12"), (GITHUB, "3.14")):
            with self.subTest(machine=machine or "GitHub", version=version):
                self.assertEqual(python_of(text, machine, version), ["setup-python"])


if __name__ == "__main__":
    unittest.main()
