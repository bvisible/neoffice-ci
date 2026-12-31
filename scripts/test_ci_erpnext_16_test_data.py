"""scripts/ci_erpnext_16_test_data.py: the site keeps the decimals its wizard gave it, its companies their accounts (22.12.2026),
and an app's before_tests finds the fiscal years before and after (31.12.2026).

ERPNext 16 makes its test records when `erpnext.tests.utils` is imported, and sets the system to two decimals for its own suite. An
app computes its quantities with that setting: a hotel's credit note gave back 0.53 of a line instead of 0.529, and two tests that
are green on Frappe 15 were red on 16 for a setting no client has. An app can also ask ERPNext for companies without accounts, for
its own records: those of ERPNext need them. frappe and erpnext are replaced by doubles that only hold the
settings and the defaults.
"""

import datetime
import importlib.abc
import importlib.machinery
import sys
import types
import unittest
from unittest import mock

import ci_erpnext_16_test_data as data


class Flags(dict):
    """frappe.flags and frappe.local.flags, one object: a dict whose keys read and write as attributes."""

    __getattr__ = dict.get
    __setattr__ = dict.__setitem__


class TheSite:
    """What the script reads and writes of frappe: the settings of the system, and the defaults."""

    def __init__(self):
        self.settings = {"float_precision": "3", "currency_precision": ""}
        self.defaults = {"float_precision": "3"}
        self.hooks = []
        self.years = {}
        self.has_a_company = False
        self.clock = datetime.datetime(2027, 1, 1, 3, 30)  # India's, on 31 December at 17:00 in New York
        site = self
        flags = Flags()
        self.frappe = types.SimpleNamespace(
            init=lambda **k: None,
            connect=lambda: None,
            destroy=lambda: None,
            clear_cache=lambda: None,
            set_user=lambda user: None,
            get_hooks=lambda *a, **k: site.hooks,
            get_attr=lambda hook: hook,
            get_installed_apps=lambda: ["frappe", "erpnext", "an_app"],
            get_all=lambda doctype, **k: ["_Test Company"],
            get_doc=self.get_doc,
            utils=types.SimpleNamespace(now_datetime=lambda: site.clock),
            permissions=types.SimpleNamespace(AUTOMATIC_ROLES=()),
            flags=flags,
            local=types.SimpleNamespace(flags=flags),
            db=types.SimpleNamespace(
                a_row_exists=lambda doctype: site.has_a_company,
                exists=lambda doctype, name: doctype != "Fiscal Year" or name["year_start_date"] in site.years,
                commit=lambda: None,
                get_value=lambda *a, **k: "a name",
                get_single_value=lambda doctype, field: site.settings.get(field),
                set_single_value=self.set_single_value,
                set_default=lambda key, value: site.defaults.__setitem__(key, value),
            ),
        )

    def setup_complete(self, answers):
        """The wizard: the year it is told, and the clock of New York from then on."""
        year = answers["fy_start_date"][:4]
        self.years[f"{year}-01-01"] = year
        self.has_a_company = True
        self.clock = datetime.datetime(2026, 12, 31, 17, 0)

    def get_doc(self, *args):
        if isinstance(args[0], dict):
            return types.SimpleNamespace(insert=lambda: self.years.update({args[0]["year_start_date"]: args[0]["year"]}))
        return types.SimpleNamespace(add_roles=lambda *roles: None)

    def set_single_value(self, doctype, field, value=None):
        if doctype == "System Settings":
            self.settings[field] = value


class TheRecordsOfErpnext(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """`import erpnext.tests.utils`, which sets the system to two decimals as BootStrapTestData does."""

    def __init__(self, site):
        self.site = site

    def find_spec(self, name, path=None, target=None):
        if name in ("erpnext", "erpnext.tests", "erpnext.tests.utils"):
            return importlib.machinery.ModuleSpec(name, self, is_package=name != "erpnext.tests.utils")

    def exec_module(self, module):
        if module.__name__ == "erpnext.tests.utils":
            self.site.companies_with_accounts = not self.site.frappe.local.flags.ignore_chart_of_accounts
            for field in ("float_precision", "currency_precision"):
                self.site.settings[field] = self.site.defaults[field] = "2"


class TestTheSiteOfASuite(unittest.TestCase):
    def make(self, site):
        finder = TheRecordsOfErpnext(site)
        sys.meta_path.insert(0, finder)
        self.addCleanup(sys.meta_path.remove, finder)
        page = "frappe.desk.page.setup_wizard.setup_wizard"
        packages = {page.rsplit(".", n)[0]: types.ModuleType(page.rsplit(".", n)[0]) for n in (1, 2, 3)}
        wizard = types.SimpleNamespace(setup_complete=site.setup_complete)
        with mock.patch.dict(sys.modules, {"frappe": site.frappe, **packages, page: wizard}):
            data.make("a_site")
            self.assertIn("erpnext.tests.utils", sys.modules, "the records were not made: the test proves nothing")

    def test_the_companies_have_their_accounts_whatever_the_app_asked_for_its_own_records(self):
        """The CRM's before_tests asks for companies without accounts: its suite stopped before its first test (22.12.2026,
        « Could not find Parent Account: Bank Accounts - _TC »)."""
        site = TheSite()
        site.hooks = [lambda: site.frappe.flags.__setitem__("ignore_chart_of_accounts", True)]
        self.make(site)
        self.assertTrue(site.companies_with_accounts)

    def test_the_app_finds_the_years_before_and_after_for_its_own_records(self):
        """mint's before_tests dates invoices a few days back: on a site born on 1 January its suite stopped before its first
        test (31.12.2026, « Posting Date 12-28-2026 is not in any active Fiscal Year »). The wizard changes the clock of the
        site: the years are those beside the one it was given, not beside the one read after it."""
        site = TheSite()
        seen = {}
        site.hooks = [lambda: seen.update(site.years)]
        self.make(site)
        self.assertEqual(
            seen,
            {"2026-01-01": "_Test Fiscal Year 2026", "2027-01-01": "2027", "2028-01-01": "_Test Fiscal Year 2028"},
        )

    def test_the_site_keeps_the_decimals_of_its_wizard(self):
        site = TheSite()
        self.make(site)

        self.assertEqual(site.settings, {"float_precision": "3", "currency_precision": ""})
        self.assertEqual(site.defaults["float_precision"], "3")
        self.assertEqual(site.defaults["currency_precision"], "")


if __name__ == "__main__":
    unittest.main()
