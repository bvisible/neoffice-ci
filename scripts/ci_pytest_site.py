"""pytest plugin of the CI: the test site is open while an app's pytest files play, as `bench run-tests` opens it.

The runner of Frappe opens the site before it reads a test file; pytest opens nothing. A file that calls a method of Frappe, or
reads its cache, was red under pytest for that alone: 67 tests of one app and 1 of another, on 27.12.2026, all green once the
site is open. Nobody saw it, because no CI played those files.

Asked for by the app (`pytest_site: true`), never by default: some suites lay a fake `frappe` and must not find the real one, and
an app may open the site in a conftest.py of its own.

Loaded by the pytest step of frappe-app-ci.yml: `-p ci_pytest_site`, from the folder of the sites, with the folder of this file on
PYTHONPATH. Another site than that of the CI: PYTEST_SITE. What the tests wrote and did not commit is taken back at the end.
"""

import os


def pytest_sessionstart(session):
    import frappe

    frappe.init(site=os.environ.get("PYTEST_SITE", "test_site"), sites_path=".")
    frappe.flags.in_test = True
    if hasattr(frappe, "in_test"):  # what Frappe 16 reads
        frappe.in_test = True
    frappe.connect()
    session.config.add_cleanup(close)


def close():
    import frappe

    frappe.db.rollback()
    frappe.destroy()
