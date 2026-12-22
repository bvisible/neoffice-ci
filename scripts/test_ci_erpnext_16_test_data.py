"""scripts/ci_erpnext_16_test_data.py: the site keeps the decimals its wizard gave it (22.12.2026).

ERPNext 16 makes its test records when `erpnext.tests.utils` is imported, and sets the system to two decimals for its own suite. An
app computes its quantities with that setting: a hotel's credit note gave back 0.53 of a line instead of 0.529, and two tests that
are green on Frappe 15 were red on 16 for a setting no client has. frappe and erpnext are replaced by doubles that only hold the
settings and the defaults.
"""

import importlib.abc
import importlib.machinery
import sys
import types
import unittest
from unittest import mock

import ci_erpnext_16_test_data as data


class TheSite:
    """What the script reads and writes of frappe: the settings of the system, and the defaults."""

    def __init__(self):
        self.settings = {"float_precision": "3", "currency_precision": ""}
        self.defaults = {"float_precision": "3"}
        site = self
        self.frappe = types.SimpleNamespace(
            init=lambda **k: None,
            connect=lambda: None,
            destroy=lambda: None,
            clear_cache=lambda: None,
            set_user=lambda user: None,
            get_hooks=lambda *a, **k: [],
            get_installed_apps=lambda: ["frappe", "erpnext", "an_app"],
            get_all=lambda doctype, **k: ["_Test Company"],
            get_doc=lambda *a: types.SimpleNamespace(add_roles=lambda *roles: None),
            permissions=types.SimpleNamespace(AUTOMATIC_ROLES=()),
            flags=types.SimpleNamespace(),
            db=types.SimpleNamespace(
                a_row_exists=lambda doctype: True,
                exists=lambda *a: True,
                commit=lambda: None,
                get_value=lambda *a, **k: "a name",
                get_single_value=lambda doctype, field: site.settings.get(field),
                set_single_value=self.set_single_value,
                set_default=lambda key, value: site.defaults.__setitem__(key, value),
            ),
        )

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
            for field in ("float_precision", "currency_precision"):
                self.site.settings[field] = self.site.defaults[field] = "2"


class TestTheDecimalsOfTheSite(unittest.TestCase):
    def test_the_site_keeps_the_decimals_of_its_wizard(self):
        site = TheSite()
        finder = TheRecordsOfErpnext(site)
        sys.meta_path.insert(0, finder)
        self.addCleanup(sys.meta_path.remove, finder)
        with mock.patch.dict(sys.modules, {"frappe": site.frappe}):
            data.make("a_site")
            self.assertIn("erpnext.tests.utils", sys.modules, "the records were not made: the test proves nothing")

        self.assertEqual(site.settings, {"float_precision": "3", "currency_precision": ""})
        self.assertEqual(site.defaults["float_precision"], "3")
        self.assertEqual(site.defaults["currency_precision"], "")


if __name__ == "__main__":
    unittest.main()
