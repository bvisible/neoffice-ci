#!/usr/bin/env bash
# Python 3.14 (Frappe 16's) for a job that runs on our CI machine: the machine's tool cache holds 3.10 to 3.12, owned by root,
# so setup-python dies there on "mkdir: cannot create directory '/opt/hostedtoolcache/Python/3.14.11': Permission denied"
# (21.12.2026, the first carry of eight private repositories). uv brings the interpreter and makes a virtual environment, both
# in the job's own HOME, which the machine empties after each job: nothing a job installs reaches the next one.
#
# Only the archive uv downloads goes to the cache the runners share. The interpreter itself was there at first, and the machine
# drops that cache while jobs run when its disk is short (disk-guard.sh, at 85 %): on 22.12.2026 three suites of Frappe 16 lost
# their Python in the middle (« No module named 'multiprocessing.pool' », « bench: cannot execute: required file not found »).
#
# Leaves what setup-python leaves: `pythonLocation`, and its bin first on the PATH of the next steps.
#
#     curl -sfL https://raw.githubusercontent.com/bvisible/neoffice-ci/main/scripts/ci_python_314.sh | bash
set -euo pipefail
here="$HOME/python-3.14"
export UV_PYTHON_INSTALL_DIR="$HOME/uv-pythons"
export UV_PYTHON_CACHE_DIR="${UV_CACHE_DIR:-$HOME/.cache/uv}/python-archives"
command -v uv > /dev/null || python3 -m pip install --quiet --user uv
uv="$(command -v uv || echo "$HOME/.local/bin/uv")"
for attempt in 1 2 3; do
  "$uv" python install --quiet 3.14 && break
  [ "$attempt" = 3 ] && { echo "::error::Python 3.14 could not be brought to this machine"; exit 1; }
  sleep 10
done
"$uv" venv --quiet --seed --python 3.14 --python-preference only-managed "$here"
"$here/bin/python" -c 'import sys; assert sys.version_info[:2] == (3, 14); print("Python", sys.version.split()[0], sys.prefix)'
{ echo "pythonLocation=$here"; echo "Python_ROOT_DIR=$here"; } >> "$GITHUB_ENV"
echo "$here/bin" >> "$GITHUB_PATH"
