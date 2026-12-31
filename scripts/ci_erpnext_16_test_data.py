"""The test data of ERPNext on a new Frappe 16 site, for the suite of an app that is not ERPNext.

Run by the build + tests jobs of frappe-app-ci.yml when a caller asks for `frappe_major`, from the `sites` folder of the
bench:  ../env/bin/python ci_erpnext_16_test_data.py test_site

On Frappe 15 the workflow calls erpnext.setup.utils.before_tests: the setup wizard (a company, warehouse types, a fiscal
year), every role to Administrator, the defaults of the tests. The records of the tests themselves (_Test Company, _Test
Item…) come from the test_records.json files, which the test runner reads. ERPNext 16 removed both: its own suite makes
everything in BootStrapTestData, when its module erpnext.tests.utils is imported, which only its own tests do. The suite of
another app then finds a site with no company and no record. This does them in the order of Frappe 15: the company, the
before_tests of the app under test (its own fields, which `install-app` alone does not lay), then the records.
"""

import os
import sys


def wizard(year):
    """What before_tests of ERPNext 15 gave the setup wizard: the site of a Frappe 16 run starts as the other one does."""
    return {
        "currency": "USD",
        "full_name": "Test User",
        "company_name": "Wind Power LLC",
        "timezone": "America/New_York",
        "company_abbr": "WP",
        "industry": "Manufacturing",
        "country": "United States",
        "fy_start_date": f"{year}-01-01",
        "fy_end_date": f"{year}-12-31",
        "language": "english",
        "company_tagline": "Testing",
        "email": "test@erpnext.com",
        "password": "test",
        "chart_of_accounts": "Standard",
    }


def years_beside(year):
    """The fiscal years before and after this one, as a client has them, named as ERPNext's own records name them.

    The wizard gives the year of today alone, and the before_tests of an app runs before those records. In the first days of
    January, what it dates a few days back was refused: mint's invoices of 28 December 2026 stopped its suite before the
    first test, on a site born on 1 January 2027."""
    import frappe

    for other in (year - 1, year + 1):
        start = f"{other}-01-01"
        if not frappe.db.exists("Fiscal Year", {"year_start_date": start}):
            frappe.get_doc(
                {
                    "doctype": "Fiscal Year",
                    "year": f"_Test Fiscal Year {other}",
                    "year_start_date": start,
                    "year_end_date": f"{other}-12-31",
                }
            ).insert()


# The settings of the system ERPNext's test data changes and an app reads in every amount it computes
DECIMALS = ("float_precision", "currency_precision")


def put_back(decimals):
    """The decimals the wizard gave the site, in the settings and in the defaults Frappe reads them from."""
    import frappe

    for field, value in decimals.items():
        frappe.db.set_single_value("System Settings", field, value)
        frappe.db.set_default(field, value)


def make(site):
    import frappe

    frappe.init(site=site, sites_path=".")
    frappe.connect()
    try:
        frappe.flags.in_test = True
        frappe.in_test = True
        frappe.set_user("Administrator")
        # Read once: the wizard also moves the site from India's clock to New York's, ten hours behind. On the evening of 31 December
        # the site was born with 2027, then read 2026 here and got 2025: 2026 itself was missing.
        year = frappe.utils.now_datetime().year
        if not frappe.db.a_row_exists("Company"):
            from frappe.desk.page.setup_wizard.setup_wizard import setup_complete

            setup_complete(wizard(year))
        years_beside(year)
        frappe.db.commit()

        # The runner calls them too, but after this: a record that an app's hook reads through a field of the app was then
        # refused (« Unknown column »), and the first refusal ended the run before its first test.
        for hook in frappe.get_hooks("before_tests", app_name=frappe.get_installed_apps()[-1]):
            frappe.get_attr(hook)()
        frappe.db.commit()
        # The CRM's asks ERPNext for companies without their accounts, for the records of its own tests. ERPNext's records hang
        # their accounts under those of _Test Company: without them the run stopped here. The runner calls the hook again.
        frappe.local.flags.pop("ignore_chart_of_accounts", None)

        # ERPNext's records come with settings of its own suite: two decimals for every quantity, where the wizard gives three to
        # a client. A quantity of an app was then rounded to the hundredth (neohotel: 26.67 left on a line instead of 26.70).
        decimals = {field: frappe.db.get_single_value("System Settings", field) for field in DECIMALS}

        # The import makes the records. A record one of our apps refuses is named in the log and left out (our erpnext,
        # RecordByRecord). Not a second BootStrapTestData() here: upstream's own class stops at the first refusal.
        import erpnext.tests.utils  # noqa: F401

        if not frappe.db.exists("Company", "_Test Company"):
            sys.exit("erpnext.tests.utils was imported and made no _Test Company: the suite would run without its records")
        frappe.db.commit()

        roles = set(frappe.get_all("Role", pluck="name")) - set(frappe.permissions.AUTOMATIC_ROLES)
        frappe.get_doc("User", "Administrator").add_roles(*sorted(roles))
        # set_defaults_for_tests of our ERPNext 15: a customer group that is not a group, the root territory
        defaults = {
            "customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name", order_by="lft asc"),
            "territory": frappe.db.get_value("Territory", {"parent_territory": ("is", "not set")}, "name"),
        }
        frappe.db.set_single_value("Selling Settings", defaults)
        for key, value in defaults.items():
            frappe.db.set_default(key, value)
        put_back(decimals)
        frappe.db.set_single_value("Stock Settings", "auto_insert_price_list_rate_if_missing", 0)
        frappe.db.commit()
        frappe.clear_cache()
        print("companies:", ", ".join(frappe.get_all("Company", pluck="name")))
    finally:
        frappe.destroy()


if __name__ == "__main__":
    if len(sys.argv) != 2 or not os.path.isdir(sys.argv[1]):
        sys.exit("usage, from the sites folder of a bench: ci_erpnext_16_test_data.py <site>")
    make(sys.argv[1])
