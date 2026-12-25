"""`concerned_only` in frappe-app-ci.yml: chosen in the gate, played in one step, and nothing changes for who does not ask.

The file is read as text (the self tests install no YAML library).
"""

import pathlib
import re
import unittest

WORKFLOW = pathlib.Path(__file__).resolve().parent.parent / ".github" / "workflows" / "frappe-app-ci.yml"


def job(text, name):
    return re.search(rf"(?ms)^  {re.escape(name)}:\n(.*?)(?=^  [A-Za-z0-9_-]+:\n|\Z)", text).group(1)


def step(block, name):
    found = [part for part in re.split(r"(?m)^      - (?:name: )", block) if part.startswith(name + "\n")]
    assert len(found) == 1, f"{name}: {len(found)}"
    return found[0]


class ConcernedOnly(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WORKFLOW.read_text(encoding="utf-8")
        cls.gate = job(cls.text, "gate")
        cls.sides = {name: job(cls.text, name) for name in ("tests", "tests-mini")}

    def test_it_is_off_unless_asked(self):
        declared = re.search(r"(?ms)^      concerned_only:\n(.*?)(?=^      \w+:\n)", self.text).group(1)
        self.assertRegex(declared, r"(?m)^        default: false$")
        self.assertIn("if: ${{ inputs.concerned_only }}", step(self.gate, "Which tests does this change concern?"))

    def test_without_a_list_no_test_job_starts(self):
        for name, block in self.sides.items():
            with self.subTest(job=name):
                self.assertIn("(!inputs.concerned_only || needs.gate.outputs.concerned != '')", block.split("steps:")[0])

    def test_the_whole_suite_and_the_picked_tests_never_play_in_one_run(self):
        for name, block in self.sides.items():
            with self.subTest(job=name):
                self.assertIn("!inputs.concerned_only", step(block, "Run tests"))
                self.assertIn("!inputs.concerned_only", step(block, "Run tests (parallel runner, one chunk — per-file isolation)"))
                played = step(block, "Run the tests this change concerns")
                self.assertIn("if: ${{ inputs.concerned_only }}", played)
                self.assertIn('tee "$RUNNER_TEMP/test-output.log"', played, "the report reads that log")
                self.assertIn("set -o pipefail", played, "a red run must not hide behind tee")

    def test_the_bench_of_each_side_is_its_own(self):
        self.assertNotIn("env.BENCH", self.sides["tests"])
        self.assertNotIn("/home/runner/", self.sides["tests-mini"])

    def test_on_our_machine_it_asks_for_a_place_as_a_short_job(self):
        place = step(self.sides["tests-mini"], "Take a place on the CI machine (four heavy suites at most at once)")
        self.assertIn("CI_SLOT_SHORT: ${{ inputs.concerned_only && '1' || '' }}", place)

    def test_a_push_whose_run_was_replaced_is_judged_by_the_guards_of_the_next(self):
        self.assertIn("base: ${{ steps.concerned.outputs.base }}", self.gate)
        for name in ("client-names", "french-spaces", "whitelist-permissions", "dialogs", "mics", "tests", "tests-mini"):
            with self.subTest(job=name):
                block = job(self.text, name)
                self.assertIn("    needs: gate\n", block)
                self.assertIn("!cancelled()", block.split("steps:")[0], "a gate that fails must not switch the guard off")
                self.assertRegex(block, r"(?:BASE|BEFORE): \$\{\{ needs\.gate\.outputs\.base \|\| ")
                self.assertNotRegex(block, r"(?:BASE|BEFORE): \$\{\{ github\.event")

    def test_the_count_that_stops_nothing_waits_for_the_night(self):
        self.assertIn("if: ${{ inputs.guards && !inputs.concerned_only }}", job(self.text, "semgrep-report").split("steps:")[0])

    def test_the_token_is_never_on_a_command_line(self):
        chosen = step(self.gate, "Which tests does this change concern?")
        self.assertNotIn("x-access-token:$", chosen)
        self.assertNotRegex(chosen, r"git .*GITHUB_TOKEN")


if __name__ == "__main__":
    unittest.main()
