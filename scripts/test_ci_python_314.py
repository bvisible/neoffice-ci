"""scripts/ci_python_314.sh: the job's Python is the job's own, and outlives the cache the runners share.

On 22.12.2026 the disk of our CI machine passed 85 % and its guard dropped the shared caches, as it is meant to. The interpreter
of Frappe 16 was in one of them: three suites that were running on it died, each with another message. The script is run here
with a fake `uv` that lays the interpreter where it is told to, and the shared cache is removed afterwards.
"""

import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(os.environ.get("CI_PYTHON_HELPER", Path(__file__).resolve().parent / "ci_python_314.sh"))

FAKE_UV = """#!/usr/bin/env bash
set -euo pipefail
base="$UV_PYTHON_INSTALL_DIR/cpython-3.14"
case "$1" in
  python)
    mkdir -p "$base/bin"
    printf '#!/usr/bin/env bash\\necho "Python 3.14 of the test"\\n' > "$base/bin/python"
    chmod +x "$base/bin/python"
    if [ -n "${UV_PYTHON_CACHE_DIR:-}" ]; then mkdir -p "$UV_PYTHON_CACHE_DIR"; touch "$UV_PYTHON_CACHE_DIR/archive"; fi ;;
  venv)
    here="${!#}"
    mkdir -p "$here/bin"
    ln -s "$base/bin/python" "$here/bin/python" ;;
esac
"""


class TestThePythonOfAJob(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="ci-python-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.home, self.shared, fakes = (self.root / name for name in ("home", "shared", "fakes"))
        for folder in (self.home, self.shared, fakes):
            folder.mkdir()
        (fakes / "uv").write_text(FAKE_UV)
        (fakes / "uv").chmod(0o755 | stat.S_IXUSR)
        self.env = {
            "HOME": str(self.home),
            "PATH": f"{fakes}:/usr/bin:/bin",
            "UV_CACHE_DIR": str(self.shared / "uv"),
            "GITHUB_ENV": str(self.root / "env"),
            "GITHUB_PATH": str(self.root / "path"),
        }
        out = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=self.env, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)

    def python(self):
        return subprocess.run([str(self.home / "python-3.14/bin/python")], capture_output=True, text=True, timeout=60)

    def test_the_python_still_runs_once_the_shared_cache_is_dropped(self):
        self.assertEqual(self.python().returncode, 0)
        shutil.rmtree(self.shared)
        self.assertEqual(self.python().stdout.strip(), "Python 3.14 of the test")

    def test_what_is_downloaded_is_kept_for_the_next_job(self):
        self.assertTrue((self.shared / "uv/python-archives/archive").exists())

    def test_the_next_steps_find_it_first(self):
        self.assertEqual((self.root / "path").read_text().strip(), str(self.home / "python-3.14/bin"))
        self.assertIn(f"pythonLocation={self.home}/python-3.14", (self.root / "env").read_text())


if __name__ == "__main__":
    unittest.main()
