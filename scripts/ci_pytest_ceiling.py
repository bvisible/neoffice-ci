"""pytest plugin of the CI: a suite stopped at its ceiling says which test it was playing, and which ones took its time.

On 24.12.2026 a pass of 2 500 tests was killed after 45 minutes with 478 of them played: the log held dots, and nothing told a
test that hangs from a machine out of breath. This plugin interrupts pytest itself, after CI_PYTEST_CEILING seconds, as Ctrl-C
would: pytest then writes its red tests, and the plugin the test it was playing and the slowest ones. The ids lose their
parameters, which may hold data.

Not `timeout -s INT -k 60`: on GitHub's Linux it killed the suite at once (exit 137), and the log held dots again. `timeout`
stays around the step, a minute later, for a suite that does not answer.

Loaded by the pytest step of frappe-app-ci.yml: `-p ci_pytest_ceiling`, with the folder of this file on PYTHONPATH.
"""

import os
import signal
import threading
import time

SLOWEST = 10

_spent: dict[str, float] = {}
_playing: tuple[str, float] | None = None


def _name(nodeid: str) -> str:
    return nodeid.split("[", 1)[0]


def pytest_configure(config):
    ceiling = float(os.environ.get("CI_PYTEST_CEILING") or 0)
    if ceiling:
        # a thread, not signal.alarm: a test may set an alarm of its own, and there is one per process
        signal.signal(signal.SIGINT, signal.default_int_handler)
        watch = threading.Timer(ceiling, os.kill, (os.getpid(), signal.SIGINT))
        watch.daemon = True
        watch.start()


def pytest_runtest_logstart(nodeid, location):
    global _playing
    _playing = (_name(nodeid), time.monotonic())


def pytest_runtest_logreport(report):
    name = _name(report.nodeid)
    _spent[name] = _spent.get(name, 0.0) + report.duration


def pytest_runtest_logfinish(nodeid, location):
    global _playing
    _playing = None


def pytest_terminal_summary(terminalreporter, exitstatus):
    if int(exitstatus) != 2:  # 2: interrupted
        return
    if _playing:
        name, since = _playing
        terminalreporter.write_line(f"it was playing {name}, for {time.monotonic() - since:.0f} s")
    for name, seconds in sorted(_spent.items(), key=lambda one: -one[1])[:SLOWEST]:
        terminalreporter.write_line(f"among the slowest: {seconds:.1f} s {name}")
