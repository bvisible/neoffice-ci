#!/usr/bin/env python3
"""`bench run-tests --app X`, on some of its test files only (frappe-app-ci.yml, `concerned_only`).

    cd sites && ../env/bin/python ci_run_concerned.py picked.json frappe --site test_site run-tests --app X

`bench run-tests` takes one module or the whole app: a process per module would pay the start of Frappe and the app's
before_tests a hundred times over. This runs the very command of the bench and only leaves out, when it walks through the
app, the test files that `picked.json` (a list of paths, from the root of the repository) does not name: same order, same
before_tests, same test records, one process. Frappe 15 collects in `frappe.test_runner._add_test`, Frappe 16 in
`frappe.testing.discovery.iter_app_test_modules`.

A run that found none of the files it was given is red: « Ran 0 tests » says OK.
"""

import json
import os
import sys


def module_of(path: str) -> str:
    return path[: -len(".py")].replace("/", ".")


def keep_only(wanted: set, found: set) -> None:
    """Make the framework's own walk skip every test module but the wanted ones; `found` gets those it met."""
    try:
        from frappe.testing import discovery
    except ImportError:
        discovery = None
    if discovery:
        every = discovery.iter_app_test_modules

        def some(apps):
            for app, module, path in every(apps):
                if module in wanted:
                    found.add(module)
                    yield app, module, path

        discovery.iter_app_test_modules = some
        return

    import frappe
    from frappe import test_runner

    add = test_runner._add_test

    def add_wanted(app, path, filename, *args, **kwargs):
        relative = os.path.relpath(os.path.join(path, filename), os.path.dirname(frappe.get_app_path(app)))
        module = module_of(relative.replace(os.path.sep, "/"))
        if module in wanted:
            found.add(module)
            return add(app, path, filename, *args, **kwargs)

    test_runner._add_test = add_wanted


def main() -> int:
    with open(sys.argv[1]) as handle:
        wanted = {module_of(path) for path in json.load(handle)}
    if not wanted:
        print("no test file was picked: nothing to run")
        return 1
    # As `python -m frappe.utils.bench_helper` from the folder of the sites.
    sys.path[0] = os.getcwd()
    sys.argv = ["bench", *sys.argv[2:]]
    found: set = set()
    keep_only(wanted, found)

    from frappe.utils import bench_helper

    code = 0
    try:
        bench_helper.main()
    except SystemExit as stop:
        code = stop.code if isinstance(stop.code, int) else int(bool(stop.code))
    missing = sorted(wanted - found)
    print(f"{len(found)} of the {len(wanted)} picked test files were collected")
    if missing:
        print("not met on the way: " + ", ".join(missing[:20]))
    if not found:
        print("none of the picked test files was found: this run judged nothing")
        return code or 1
    return code


if __name__ == "__main__":
    sys.exit(main())
