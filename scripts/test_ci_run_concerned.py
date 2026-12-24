"""The runner of the concerned tests keeps the framework's own walk and leaves out the files that were not picked.

A small `frappe` stands in for the framework, in the shape of each version: Frappe 15 collects file by file in
`frappe.test_runner._add_test`, Frappe 16 walks in `frappe.testing.discovery.iter_app_test_modules`.
"""

import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

RUNNER = pathlib.Path(__file__).resolve().parent / "ci_run_concerned.py"
COMMON = {
    "frappe/__init__.py": "import os\n\ndef get_app_path(app):\n    return os.path.join(os.environ['APPS'], app, app)\n",
    "frappe/utils/__init__.py": "",
}
ON_15 = {
    **COMMON,
    "frappe/test_runner.py": (
        "import os\nimport frappe\n\n"
        "def run_all_tests(app):\n"
        "    for path, _folders, files in os.walk(frappe.get_app_path(app)):\n"
        "        for name in sorted(files):\n"
        "            if name.startswith('test_'):\n"
        "                _add_test(app, path, name, False, None)\n\n"
        "def _add_test(app, path, filename, verbose, test_suite=None):\n"
        "    print('collected', filename)\n"
    ),
    "frappe/utils/bench_helper.py": (
        "import sys\n\n"
        "def main():\n"
        "    print('argv', sys.argv[1:])\n"
        "    import frappe.test_runner\n"
        "    frappe.test_runner.run_all_tests(sys.argv[-1])\n"
        "    sys.exit(CODE)\n\nCODE = 0\n"
    ),
}
ON_16 = {
    **COMMON,
    "frappe/testing/__init__.py": "",
    "frappe/testing/discovery.py": (
        "import os\nfrom pathlib import Path\nimport frappe\n\n"
        "def iter_app_test_modules(apps):\n"
        "    for app in apps:\n"
        "        root = Path(frappe.get_app_path(app))\n"
        "        for path in sorted(root.rglob('test_*.py')):\n"
        "            yield app, '.'.join(path.relative_to(root.parent).with_suffix('').parts), path\n\n"
        "def discover_all_tests(apps):\n"
        "    for _app, _module, path in iter_app_test_modules(apps):\n"
        "        print('collected', path.name)\n"
    ),
    "frappe/utils/bench_helper.py": (
        "import sys\n\n"
        "def main():\n"
        "    from frappe.testing import discovery\n"
        "    discovery.discover_all_tests([sys.argv[-1]])\n"
        "    sys.exit(CODE)\n\nCODE = 0\n"
    ),
}


class TheRunner(unittest.TestCase):
    def run_it(self, framework, picked, code=0):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            for path, text in framework.items():
                target = root / "env" / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text.replace("CODE = 0", f"CODE = {code}"))
            for name in ("tests/test_a.py", "tests/test_b.py", "shop/doctype/card/test_card.py"):
                target = root / "apps" / "shop" / "shop" / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("")
            (root / "sites").mkdir()
            (root / "picked.json").write_text(json.dumps(picked))
            done = subprocess.run(
                [sys.executable, str(RUNNER), str(root / "picked.json"), "frappe", "--site", "s", "run-tests", "--app", "shop"],
                cwd=root / "sites",
                capture_output=True,
                text=True,
                env={**os.environ, "PYTHONPATH": str(root / "env"), "APPS": str(root / "apps")},
            )
        return done.returncode, done.stdout + done.stderr

    def test_only_the_picked_files_are_collected_on_both_versions(self):
        picked = ["shop/tests/test_b.py", "shop/shop/doctype/card/test_card.py"]
        for name, framework in (("15", ON_15), ("16", ON_16)):
            with self.subTest(frappe=name):
                code, out = self.run_it(framework, picked)
                self.assertEqual(code, 0, out)
                self.assertIn("collected test_b.py", out)
                self.assertIn("collected test_card.py", out)
                self.assertNotIn("collected test_a.py", out)
                self.assertIn("2 of the 2 picked test files were collected", out)

    def test_the_command_is_the_one_of_the_bench(self):
        self.assertIn("argv ['frappe', '--site', 's', 'run-tests', '--app', 'shop']", self.run_it(ON_15, ["shop/tests/test_a.py"])[1])

    def test_a_red_suite_stays_red(self):
        for framework in (ON_15, ON_16):
            self.assertEqual(self.run_it(framework, ["shop/tests/test_a.py"], code=1)[0], 1)

    def test_a_run_that_collected_nothing_is_red(self):
        for framework in (ON_15, ON_16):
            code, out = self.run_it(framework, ["shop/tests/test_gone.py"])
            self.assertEqual(code, 1, out)
            self.assertIn("judged nothing", out)
        self.assertEqual(self.run_it(ON_15, [])[0], 1)


if __name__ == "__main__":
    unittest.main()
